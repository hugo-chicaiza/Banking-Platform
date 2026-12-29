"""Consulta de destino de transferencias internas de ventanilla."""

from datetime import datetime
from decimal import Decimal
from typing import Any, NoReturn

from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.operador import exigir_id_interno
from app.modules.aprobaciones.congelacion import congelar
from app.modules.caja import aprobacion_monetaria, service
from app.modules.caja import repository as caja_repo
from app.modules.caja.schemas import (
    Comprobante,
    CuentaDestino,
    TransferenciaVentanilla,
    peticion_estable,
)
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.contabilidad.repository import obtener_por_id
from app.modules.cuentas import repository as cuentas_repo
from app.modules.cuentas.service import activar_si_corresponde, cuenta_operable
from app.modules.organizacion import socios
from app.modules.parametros.general import verificar_funcion
from app.modules.parametros.schemas import CobroComision
from app.modules.transacciones import (
    cobro_ventanilla,
    inusuales,
    nucleo,
    repository,
)
from app.modules.transacciones.contabilidad_ventanilla import (
    ConfiguracionCanal,
    configuracion_canal,
)
from app.modules.transacciones.dependencias import (
    DatosAsiento,
    DependenciasOperacion,
    Numeracion,
)
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
    reservar_comprobante_ventanilla,
)

ENVIO = "Transferencia_Enviada"
RECEPCION = "Transferencia_Recibida"
PLANTILLA = "CUENTAS_TRANSFERENCIA_INTERNA"
# D10: bandera sensible por agencia; se consulta en la agencia de origen.
FUNCION = "FUNCION_CAJA_TRANSFERENCIA"


def consultar_destino(conn: Connection, numero: str) -> CuentaDestino:
    fila = (
        conn.execute(
            text("""
            SELECT c.IdCuenta,
                   COALESCE(NULLIF(TRIM(cl.RazonSocial), ''),
                            NULLIF(TRIM(CONCAT_WS(' ', cl.Nombres, cl.Apellidos)), ''))
                       AS NombreTitular
            FROM Cuentas.Cuenta c
            JOIN Clientes.Cliente cl ON cl.IdCliente=c.IdCliente
            WHERE c.NumeroCuenta=:numero
        """),
            {"numero": numero},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None or not cuenta_operable(conn, fila["IdCuenta"], "C", "VENT")[0]:
        raise problema(
            422, "CUENTA_DESTINO_INVALIDA", "La cuenta no admite transferencias."
        )
    palabras = (fila["NombreTitular"] or "").split()
    if not palabras:
        raise problema(
            422, "CUENTA_DESTINO_INVALIDA", "La cuenta no admite transferencias."
        )
    extremos = [palabras[0], palabras[-1]] if len(palabras) > 1 else palabras
    return CuentaDestino(
        titular_enmascarado=" ".join(f"{palabra[0]}***" for palabra in extremos)
    )


def _id_destino(conn: Connection, numero: str) -> int | None:
    return conn.scalar(
        text("SELECT IdCuenta FROM Cuentas.Cuenta WHERE NumeroCuenta=:numero"),
        {"numero": numero},
    )


def _destino_invalido() -> HTTPException:
    return problema(
        422, "CUENTA_DESTINO_INVALIDA", "La cuenta no admite transferencias."
    )


class AdaptadorTransferencia(service.AdaptadorVentanilla[inusuales.OperacionPendiente]):
    codigos_rechazo = service.AdaptadorVentanilla.codigos_rechazo | {
        "CUENTA_DESTINO_INVALIDA",
        "OPERACION_SOLO_SOCIOS",
        "AUTORIZACION_TERCEROS_REQUERIDA",
    }

    def __init__(
        self,
        deps: DependenciasOperacion,
        usuario: Usuario,
        cajero: int,
        jornada: int,
        datos: TransferenciaVentanilla,
        huella: bytes,
        ip: str,
        *,
        destino_aprobado: int | None = None,
    ) -> None:
        super().__init__(deps, usuario, cajero, jornada, datos, "Retiro", huella, ip)
        self.transferencia = datos
        self.destino: int | None = None
        self.destino_aprobado = destino_aprobado
        self.configuracion: ConfiguracionCanal | None = None
        self.cobros_recepcion: list[CobroComision] = []
        self.aprobacion_recepcion = False
        self.activa_destino = False

    def evento(self, tipo: str) -> str:
        return "CAJ_TRANSFERENCIA"

    def preparar(self, conn: Connection, fecha_hora: datetime) -> None:
        self.fecha_hora = fecha_hora
        # D10: solo la agencia de origen (la del cajero). La cuenta destinataria conserva
        # sus validaciones (cuenta operable, recepción VENT permitida, autorización).
        verificar_funcion(conn, FUNCION, fecha_hora.date(), self.usuario.agencia())

    def recuperar_sin_fila(
        self, conn: Connection
    ) -> inusuales.OperacionPendiente | None:
        super().recuperar_sin_fila(conn)
        return inusuales.recuperar(
            conn,
            self.deps.id_canal_ventanilla,
            self.datos.registro_unico,
            self.huella,
            self.cajero,
            self.id_jornada,
        )

    def bloquear_contexto(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        *,
        prevalidacion: bool,
    ) -> HTTPException | None:
        jornada = service.jornada_bloqueada(conn, self.id_jornada)
        service.verificar_alcance(self.usuario, self.cajero, jornada, ("CAJERO",))
        if jornada["Estado"] == "ABIERTA":
            caja_repo.exigir_jornada_en_dia_contable(conn, jornada, self.fecha_hora)
        self.fijar_agencia(conn, jornada)
        if (
            not prevalidacion
            and peticion.id_solicitud_aprobada is None
            and self.usuario.id_organizacion
        ):
            aprobacion_monetaria.recuperar_pendiente(
                self.usuario,
                self.id_jornada,
                self.transferencia,
                ENVIO,
                self.cajero,
                self.agencia,
            )
        return service._error_jornada_ventanilla(conn, jornada, self.id_jornada)

    def cuentas_relacionadas(self, conn: Connection, cuenta: int) -> tuple[int, ...]:
        self.destino = _id_destino(
            conn, self.transferencia.numero_cuenta_destino.get_secret_value()
        )
        if self.destino is None or self.destino == cuenta:
            raise _destino_invalido()
        if self.destino_aprobado is not None and self.destino != self.destino_aprobado:
            raise problema(
                409, "CUENTA_DESTINO_INVALIDA", "El destino original cambió."
            )
        return (self.destino,)

    def validar(
        self, conn: Connection, peticion: nucleo.Peticion, ingreso: bool
    ) -> None:
        if ingreso:
            raise problema(
                503, "CONFIGURACION_INCOMPLETA", "El envío debe ser un débito."
            )
        super().validar(conn, peticion, ingreso)
        destino = self.destino
        if (
            destino is None
            or destino == self.datos.id_cuenta
            or _id_destino(
                conn, self.transferencia.numero_cuenta_destino.get_secret_value()
            )
            != destino
            or not cuenta_operable(conn, destino, "C", "VENT")[0]
        ):
            raise _destino_invalido()
        # PAR-I01: abonar a otra persona es intermediación con ella
        titular = cuentas_repo.obtener_titular_cuenta(conn, destino)
        if titular != peticion.id_titular:
            socios.exigir_por_cuenta(conn, destino, titular)

    def validar_efectivo(self, conn: Connection, ingreso: bool) -> None:
        """La transferencia acredita una cuenta y no entrega piezas."""

    def verificar_custodio(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        monto: Decimal,
        ingreso: bool,
    ) -> None:
        if (
            self.destino is None
            or peticion.id_fecha_contable is None
            or peticion.fecha_hora is None
        ):
            raise RuntimeError("Falta el destino o la fecha de la transferencia.")
        canal = self.deps.id_canal_ventanilla
        if nucleo.tipo_configurado(conn, RECEPCION)[
            "Naturaleza"
        ] != "C" or not repository.operacion_permitida_en_canal(conn, RECEPCION, canal):
            raise problema(
                503, "CONFIGURACION_INCOMPLETA", "Falta configurar la recepción VENT."
            )
        autorizacion, cobros = nucleo.autorizar(
            conn,
            RECEPCION,
            canal,
            self.destino,
            monto,
            peticion.fecha_hora,
            capas=repository.CapasAutorizacion(
                id_fecha_contable=peticion.id_fecha_contable,
                aplicar_limite_institucional=True,
                grupos_limite=nucleo.grupos_limite(self.roles_cupo(peticion)),
                id_agencia_limite=self.agencia,
            ),
        )
        if autorizacion["CodigoRespuesta"] != "00":
            raise _destino_invalido()
        self.aprobacion_recepcion = bool(autorizacion.get("RequiereAprobacion"))
        self.cobros_recepcion = cobros or []
        # Se valida sin activar: la operación todavía puede quedar pendiente del cliente.
        punto = conn.begin_nested()
        try:
            self.activa_destino = activar_si_corresponde(
                conn, self.destino, monto, peticion.id_usuario
            )
        finally:
            punto.rollback()

    def retener(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        tipo: str,
        monto: Decimal,
        comision: Decimal,
    ) -> inusuales.OperacionPendiente | None:
        if (
            peticion.fecha_hora is None
            or peticion.id_titular is None
            or self.destino is None
            or self.persona is None
        ):
            raise RuntimeError("Estado interno incompleto de la transferencia.")
        return inusuales.retener(
            conn,
            inusuales.Orden(
                id_cliente=peticion.id_titular,
                id_cuenta=self.datos.id_cuenta,
                id_cuenta_destino=self.destino,
                id_canal=self.deps.id_canal_ventanilla,
                tipo=tipo,
                monto=monto,
                comision=comision,
                clave=peticion.clave,
                huella=self.huella,
                # Sin el número de la cuenta destino ni el del documento revisado.
                contenido={
                    "presentante": self.persona.id_cliente,
                    "tipo_documento": self.persona.tipo_documento,
                    "roles": list(self.roles_cupo(peticion)),
                },
                id_cajero=self.cajero,
                id_jornada=self.id_jornada,
                agencia=self.agencia,
                id_solicitud=peticion.id_solicitud_aprobada,
                fecha_hora=peticion.fecha_hora,
            ),
        )

    def _catalogo(
        self, conn: Connection, *, exigir_permitido: bool
    ) -> ConfiguracionCanal:
        configuracion = configuracion_canal(
            conn,
            ENVIO,
            self.deps.id_canal_ventanilla,
            "VENT",
            sin_jornada=False,
            reverso=not exigir_permitido,
        )
        if (
            configuracion.asiento not in (PLANTILLA, "CUENTAS_TRANSFERENCIA")
            or configuracion.movimiento
        ):
            raise problema(
                503,
                "CONFIGURACION_INCOMPLETA",
                "El catálogo de transferencia VENT es inválido.",
            )
        return configuracion

    def catalogar(self, conn: Connection) -> None:
        self.configuracion = self._catalogo(conn, exigir_permitido=True)
        if self.activa_destino and self.destino is not None:
            activar_si_corresponde(conn, self.destino, self.datos.monto, self.cajero)

    def numerar(
        self, conn: Connection, peticion: nucleo.Peticion, tipo: str
    ) -> Numeracion:
        if peticion.fecha_hora is None:
            raise RuntimeError("Falta la fecha de numeración.")
        if not bloquear_numeracion(conn):
            raise problema(
                503, "NUMERACION_NO_DISPONIBLE", "No se pudo reservar el consecutivo."
            )
        # Un rechazo se numera antes de `catalogar`, con la misma fila del catálogo.
        configuracion = self.configuracion or self._catalogo(
            conn, exigir_permitido=False
        )
        prefijo = configuracion.prefijo
        numero = reservar_comprobante_ventanilla(
            conn, self.agencia, self.deps.id_canal_ventanilla, prefijo
        )
        return numerar_transaccion(
            conn, peticion.fecha_hora, prefijo, configuracion.procesamiento, numero
        )

    def campos_transaccion(self, peticion: nucleo.Peticion) -> dict[str, Any]:
        return super().campos_transaccion(peticion) | {
            "id_cuenta_destino": self.destino
        }

    def registrar_efectivo(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        tipo: str,
        ingreso: bool,
        id_transaccion: int,
        id_asiento: int,
    ) -> None:
        """Una transferencia interna no mueve efectivo."""

    def requiere_aprobacion_adicional(self) -> bool:
        return self.aprobacion_recepcion

    def resultado(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        fila: nucleo.Fila,
        descripcion: str,
    ) -> Comprobante:
        return self._comprobante_origen(conn, fila, descripcion)

    def resultado_previo(self, conn: Connection, previa: nucleo.Fila) -> Comprobante:
        return self._comprobante_origen(conn, previa, "Repetición idempotente")

    def _comprobante_origen(
        self, conn: Connection, fila: nucleo.Fila, descripcion: str
    ) -> Comprobante:
        comprobante = service._comprobante(conn, fila, None, descripcion)
        comision_origen = conn.scalar(
            text("""
                SELECT COALESCE(SUM(c.MontoAplicado),0)
                FROM Transacciones.TransaccionComision c
                JOIN Transacciones.Transaccion t ON t.IdTransaccion=c.IdTransaccionCobro
                WHERE c.IdTransaccion=:id AND t.IdCuenta=:origen
            """),
            {"id": fila["IdTransaccion"], "origen": fila["IdCuenta"]},
        )
        return comprobante.model_copy(
            update={"comision": service.decimal(comision_origen)}
        )

    def solicitar_aprobacion(
        self, conn: Connection, peticion: nucleo.Peticion, tipo: str
    ) -> NoReturn:
        if peticion.fecha_hora is None:
            raise RuntimeError("Falta la fecha de la transferencia.")
        aprobacion_monetaria.solicitar(
            conn,
            self.usuario,
            self.id_jornada,
            self.transferencia,
            ENVIO,
            self.cajero,
            self.agencia,
            peticion.fecha_hora.date(),
            self.ip,
            destino=self.destino,
        )

    def contabilizar(self, conn: Connection, datos: DatosAsiento) -> int:
        if self.destino is None or self.fecha_hora is None:
            raise RuntimeError("Falta el contexto contable de la transferencia.")
        fecha = obtener_por_id(conn, datos.id_fecha_contable)
        if fecha is None:
            raise problema(
                409, "FECHA_CONTABLE_NO_CONFIGURADA", "Falta la fecha contable."
            )
        origen_sub, destino_sub = (
            conn.execute(
                text("SELECT IdSubProducto FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                {"id": cuenta},
            ).scalar_one()
            for cuenta in (self.datos.id_cuenta, self.destino)
        )
        roles: dict[tuple[str, str | None], int] = {
            (origen, "CAPITAL"): cuenta_contable(
                conn, subproducto, "CAPITAL", fecha["fecha"]
            )
            for origen, subproducto in (
                ("PRODUCTO", origen_sub),
                ("CONTRAPRODUCTO", destino_sub),
            )
        }
        repository.aplicar_movimiento_cuenta(
            conn,
            datos.id_transaccion,
            self.destino,
            "C",
            None,
            datos.monto,
            datos.id_fecha_contable,
        )
        if self.cobros_recepcion:
            comisiones_origen = set(
                conn.scalars(
                    text("""
                    SELECT IdComision FROM Transacciones.TransaccionComision
                    WHERE IdTransaccion=:id
                """),
                    {"id": datos.id_transaccion},
                )
            )
            if any(c.id_comision in comisiones_origen for c in self.cobros_recepcion):
                raise problema(
                    409,
                    "COMISION_TRANSFERENCIA_AMBIGUA",
                    "Configure una tarifa distinta para cada lado de la transferencia.",
                )
        cobro_ventanilla.registrar(
            conn, datos.id_transaccion, self.cobros_recepcion, destino=True
        )
        try:
            return generar_asiento(
                conn,
                OperacionContable(
                    codigo_plantilla=PLANTILLA,
                    clave_evento=f"TRX:{datos.id_transaccion}:{PLANTILLA}",
                    id_agencia=self.agencia,
                    id_fecha_contable=datos.id_fecha_contable,
                    id_usuario=self.cajero,
                    fecha_hora=self.fecha_hora,
                    importes={"PRINCIPAL": datos.monto},
                    id_transaccion=datos.id_transaccion,
                    cuentas_por_rol=roles,
                ),
            )
        except ErrorContable as error:
            raise problema(
                409,
                "CONTABILIZACION_TRANSFERENCIA_RECHAZADA",
                "No se pudo contabilizar la transferencia.",
            ) from error


def transferir(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    jornada: int,
    datos: TransferenciaVentanilla,
    ip: str,
    deps: DependenciasOperacion,
    *,
    id_solicitud_aprobada: int | None = None,
    destino_aprobado: int | None = None,
) -> tuple[Comprobante | inusuales.OperacionPendiente, bool]:
    cajero = exigir_id_interno(id_interno)
    contenido = peticion_estable(datos)
    del contenido["registro_unico"]
    contenido["numero_cuenta_destino"] = (
        datos.numero_cuenta_destino.get_secret_value().casefold()
    )
    huella = congelar(contenido).huella
    deps.verificar_habilitadas()
    adaptador = AdaptadorTransferencia(
        deps,
        usuario,
        cajero,
        jornada,
        datos,
        huella,
        ip,
        destino_aprobado=destino_aprobado,
    )
    peticion = nucleo.Peticion(
        usuario,
        cajero,
        ip,
        datos.registro_unico,
        huella,
        id_solicitud_aprobada=id_solicitud_aprobada,
    )
    return nucleo.ejecutar_operacion(
        conn,
        ENVIO,
        service.canal_inicial(deps),
        datos.id_cuenta,
        datos.monto,
        nucleo.ContextoOperacion(adaptador, peticion),
    )
