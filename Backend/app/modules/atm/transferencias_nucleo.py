"""E10-01: transferencia desde el cajero entre cuentas del MISMO propietario (ATM-05).

Reusa el adaptador del retiro (terminal, tarjeta, bloqueos, idempotencia) y cambia lo propio
de una transferencia: no entrega efectivo, acredita la cuenta destino y contabiliza con la
plantilla `CUENTAS_TRANSFERENCIA_INTERNA`, igual que la ventanilla.

Reglas (ver docs/E10-dudas.md):
- El destino debe existir, ser una cuenta operable del mismo cliente que la cuenta de la
  tarjeta. Los tres fallos (no existe, otro propietario, no operable) responden el mismo 404
  para que el cajero no sirva de oráculo de cuentas ajenas. Origen = destino es 422.
- Una sola transacción `Transferencia_Enviada` (como ventanilla) con el crédito destino como
  movimiento; la comisión y los cupos salen del catálogo del canal ATM.
- El tope por operación y diario vive en `Parametros.LimiteOperacion` (no en código).
- Un umbral de segunda persona rechaza con 409: el cajero no tiene a quién pedirla.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.aprobaciones.congelacion import congelar
from app.modules.atm import retiros_nucleo as base
from app.modules.atm import retiros_service, service
from app.modules.atm.schemas import AtmTransferenciaRequest
from app.modules.atm.session import SesionATM
from app.modules.atm.terminal_auth import TerminalAutenticado, revalidar_terminal
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.contabilidad.repository import obtener_por_id
from app.modules.cuentas.service import activar_si_corresponde, cuenta_operable
from app.modules.parametros.general import verificar_funcion
from app.modules.parametros.schemas import CobroComision
from app.modules.transacciones import cobro_ventanilla, nucleo, repository
from app.modules.transacciones.dependencias import DatosAsiento

ENVIO = "Transferencia_Enviada"
RECEPCION = "Transferencia_Recibida"
PLANTILLA = "CUENTAS_TRANSFERENCIA_INTERNA"
FUNCION = "FUNCION_ATM_TRANSFERENCIA"
EVENTO = "ATM_TRANSFERENCIA"


def _destino_no_encontrado():
    return problema(
        404, "CUENTA_DESTINO_NO_ENCONTRADA", "La cuenta destino no está disponible."
    )


def huella(sesion: SesionATM, entrada: AtmTransferenciaRequest) -> bytes:
    """Identidad financiera del reintento; el destino entra en minúsculas, sin la hora."""
    return congelar(
        {
            "operacion": "atm_transferencia",
            "origen": entrada.id_cuenta_origen,
            "destino": entrada.numero_cuenta_destino.get_secret_value()
            .strip()
            .casefold(),
            "monto": f"{entrada.monto:.2f}",
            "atm": sesion.id_atm,
            "tarjeta": sesion.id_tarjeta,
        }
    ).huella


def destino_del_mismo_titular(
    conn: Connection, origen: int, numero_destino: str
) -> int:
    """IdCuenta destino; 404 uniforme si no existe o es de otro propietario."""
    fila = (
        conn.execute(
            text(
                "SELECT d.IdCuenta, d.IdCliente AS ClienteDestino, o.IdCliente AS ClienteOrigen "
                "FROM Cuentas.Cuenta d CROSS JOIN Cuentas.Cuenta o "
                "WHERE d.NumeroCuenta = :numero AND o.IdCuenta = :origen"
            ),
            {"numero": numero_destino.strip(), "origen": origen},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None or fila["ClienteDestino"] != fila["ClienteOrigen"]:
        raise _destino_no_encontrado()
    if fila["IdCuenta"] == origen:
        raise problema(
            422,
            "CUENTA_DESTINO_IGUAL_ORIGEN",
            "La cuenta destino debe ser distinta de la de origen.",
        )
    return int(fila["IdCuenta"])


class AdaptadorTransferenciaATM(base.AdaptadorATM):
    def __init__(
        self,
        deps: base.DependenciasATM,
        sesion: SesionATM,
        terminal: TerminalAutenticado,
        entrada: AtmTransferenciaRequest,
    ) -> None:
        super().__init__(deps, sesion, terminal, entrada, entrada.id_cuenta_origen)
        self.transferencia = entrada
        self.destino: int | None = None
        self.fecha_hora: datetime | None = None
        self.cobros_recepcion: list[CobroComision] = []

    def evento(self, tipo: str) -> str:
        return EVENTO

    def detalle(self) -> str:
        return f"atm={self.sesion.id_atm} tarjeta={self.sesion.id_tarjeta} origen={self.id_cuenta}"

    def preparar(self, conn: Connection, fecha_hora: datetime) -> None:
        revalidar_terminal(self.terminal)
        verificar_funcion(conn, FUNCION, fecha_hora.date(), None)
        self.atm_deps.cargar(conn)
        self.fecha_hora = fecha_hora

    def validar_repeticion(self, conn: Connection, previa: nucleo.Fila) -> None:
        super().validar_repeticion(conn, previa)
        esperado = destino_del_mismo_titular(
            conn,
            self.id_cuenta,
            self.transferencia.numero_cuenta_destino.get_secret_value(),
        )
        if previa.get("IdCuentaDestino") != esperado:
            raise problema(
                409,
                "REGISTRO_UNICO_REUTILIZADO",
                "El registroUnico ya se usó en otra operación.",
            )

    def cuentas_relacionadas(self, conn: Connection, cuenta: int) -> tuple[int, ...]:
        self.destino = destino_del_mismo_titular(
            conn, cuenta, self.transferencia.numero_cuenta_destino.get_secret_value()
        )
        return (self.destino,)

    def validar(
        self, conn: Connection, peticion: nucleo.Peticion, ingreso: bool
    ) -> None:
        if ingreso:
            raise problema(
                503, "CONFIGURACION_INCOMPLETA", "El envío debe ser un débito."
            )
        if (
            self.destino is None
            or not cuenta_operable(conn, self.destino, "C", base.CODIGO_CANAL)[0]
        ):
            raise _destino_no_encontrado()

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
        canal = self.atm_deps.id_canal
        if nucleo.tipo_configurado(conn, RECEPCION)[
            "Naturaleza"
        ] != "C" or not repository.operacion_permitida_en_canal(conn, RECEPCION, canal):
            raise problema(
                503, "CONFIGURACION_INCOMPLETA", "Falta configurar la recepción ATM."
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
                grupos_limite=(),
                id_agencia_limite=self.agencia or None,
            ),
        )
        if autorizacion["CodigoRespuesta"] != "00":
            raise _destino_no_encontrado()
        if autorizacion.get("RequiereAprobacion"):
            raise problema(
                409, "APROBACION_NO_DISPONIBLE", "El canal no admite aprobación."
            )
        self.cobros_recepcion = cobros or []
        activar_si_corresponde(conn, self.destino, monto, peticion.id_usuario)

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
        """Una transferencia interna no mueve efectivo ni gavetas."""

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
            for cuenta in (self.id_cuenta, self.destino)
        )
        roles: dict[tuple[str, str | None], int] = {
            (rol, "CAPITAL"): cuenta_contable(
                conn, subproducto, "CAPITAL", fecha["fecha"]
            )
            for rol, subproducto in (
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
            propias = set(
                conn.scalars(
                    text(
                        "SELECT IdComision FROM Transacciones.TransaccionComision "
                        "WHERE IdTransaccion=:id"
                    ),
                    {"id": datos.id_transaccion},
                )
            )
            if any(c.id_comision in propias for c in self.cobros_recepcion):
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
                    id_usuario=self.terminal.audit_user_id,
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


def ejecutar_transferencia(
    conn: Connection,
    sesion: SesionATM,
    terminal: TerminalAutenticado,
    entrada: AtmTransferenciaRequest,
    ip: str,
) -> tuple[base.ComprobanteRetiro, bool]:
    """Transferencia completa. Devuelve (comprobante, es_repeticion)."""
    retiros_service.exigir_cuenta(sesion, entrada.id_cuenta_origen)
    revalidar_terminal(terminal)
    with conn.begin():
        atm = service.validar_terminal(conn, terminal.codigo_atm)
    if atm["id_atm"] != sesion.id_atm:
        raise problema(403, "TERMINAL_NO_AUTORIZADO", "El terminal no permite operar.")
    adaptador = AdaptadorTransferenciaATM(
        base.DependenciasATM(atm["id_canal"], ENVIO, PLANTILLA),
        sesion,
        terminal,
        entrada,
    )
    peticion = nucleo.Peticion(
        usuario=base.usuario_terminal(terminal, sesion),
        id_usuario=terminal.audit_user_id,
        ip=ip,
        clave=entrada.registro_unico,
        huella=huella(sesion, entrada),
    )
    return nucleo.ejecutar_operacion(
        conn,
        ENVIO,
        atm["id_canal"],
        entrada.id_cuenta_origen,
        entrada.monto,
        nucleo.ContextoOperacion(adaptador, peticion),
    )
