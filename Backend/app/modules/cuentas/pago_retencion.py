"""Prevalidación sin efectos monetarios de un pago judicial interno."""

from datetime import date
from decimal import Decimal
from hashlib import sha256
from secrets import token_hex
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StringConstraints
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, ValidarDecimal
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.contabilidad.cierre_diario_repository import bloquear_dia
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.cuentas import retenciones
from app.modules.organizacion import actividades
from app.modules.transacciones import nucleo, repository
from app.modules.transacciones.catalogo_operacion import id_canal, pais_agencia
from app.modules.transacciones.contabilidad_ventanilla import configuracion_canal
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
)
from app.modules.transacciones.sistema import CODIGO_CANAL

CODIGO = "RET-EJECUTAR"
PERMISO = "ret-ejecutar"
PERMISO_APROBAR = "ret-ejecutar:aprobar"
TIPO_TRANSACCION = "Ejecucion_Retencion"
PLANTILLA = "CUENTAS_RETENCION_PAGO"


class PagoJudicialInterno(CamelModel):
    model_config = ConfigDict(extra="forbid")
    monto: Annotated[
        Decimal,
        Field(
            gt=0,
            max_digits=18,
            decimal_places=2,
            description="Importe de este abono, positivo y no superior al remanente.",
            examples=["20.00"],
        ),
        ValidarDecimal,
    ]
    id_cliente_beneficiario: int = Field(
        gt=0,
        strict=True,
        description="Titular indicado en la instrucción, verificado contra la cuenta destino.",
    )
    evidencia_sha256: str = Field(
        pattern=r"^[a-f0-9]{64}$",
        description="SHA-256 de una instrucción ORDEN_PAGO_JUDICIAL vigente y de uso único.",
    )
    medio: Literal["Interna"]
    id_cuenta_destino: Annotated[int, Field(gt=0, le=2147483647)]
    referencia_judicial: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)
    ]


def preparar_pago_interno(
    conn: Connection,
    id_cuenta: int,
    id_retencion: int,
    agencia: str,
    datos: PagoJudicialInterno,
    fecha_contable: date,
) -> Plan:
    """Congela la instrucción y rechaza retenciones que requieren resolución manual."""
    if id_cuenta == datos.id_cuenta_destino:
        raise problema(422, "MISMA_CUENTA", "El destino debe ser distinto del origen.")
    cuentas = {
        id_: retenciones.cuenta(conn, id_, agencia)
        for id_ in sorted((id_cuenta, datos.id_cuenta_destino))
    }
    origen = cuentas[id_cuenta]
    fila = retenciones.retencion(conn, id_retencion, id_cuenta)
    if fila["TipoRetencion"] != "OrdenJudicial":
        raise problema(422, "RETENCION_NO_JUDICIAL", "La retención no es judicial.")
    if (
        fila["Estado"] != "Activa"
        or fila["FechaInicio"] > fecha_contable
        or (fila["FechaFin"] is not None and fila["FechaFin"] < fecha_contable)
    ):
        raise problema(409, "RETENCION_NO_VIGENTE", "La retención ya no está vigente.")
    if datos.referencia_judicial != fila["DocumentoReferencia"].strip():
        raise problema(
            422,
            "REFERENCIA_JUDICIAL_INVALIDA",
            "La referencia no coincide con la orden.",
        )
    if datos.id_cliente_beneficiario != cuentas[datos.id_cuenta_destino]["IdCliente"]:
        raise problema(
            409, "BENEFICIARIO_INVALIDO", "El titular no coincide con la orden."
        )
    monto = datos.monto
    restante = fila["Monto"] - fila["MontoPagado"]
    bloqueada = (
        origen["Estado"] == "Bloqueada"
        and fila.get("IdEventoBloqueo") is not None
        and fila["MontoSolicitado"] > fila["Monto"]
        and conn.execute(
            text("""
        SELECT TOP(1) IdCuentaEvento FROM Cuentas.CuentaEvento WITH (UPDLOCK,HOLDLOCK)
        WHERE IdCuenta=:id AND EstadoAnterior<>EstadoActual
        ORDER BY IdCuentaEvento DESC"""),
            {"id": id_cuenta},
        ).scalar_one_or_none()
        == fila["IdEventoBloqueo"]
    )

    if (
        (origen["Estado"] != "Activa" and not bloqueada)
        or fila["Origen"] != "Manual"
        or monto <= 0
        or monto > restante
        or restante > min(origen["Saldo"], origen["SaldoRetenido"])
    ):
        raise problema(
            409, "RETENCION_REQUIERE_REVISION", "El monto retenido requiere revisión."
        )
    if (
        conn.execute(
            text("""
        SELECT 1 WHERE NOT EXISTS (
            SELECT 1 FROM Clientes.ClienteArchivo a WITH (HOLDLOCK)
            JOIN Catalogo.ClaseDocumentoCliente d WITH (HOLDLOCK) ON d.Codigo=a.ClaseDocumento
            WHERE a.IdCliente=:cliente AND a.HashSha256=CONVERT(binary(32),:hash,2)
            AND a.EstadoAnalisis='Limpio' AND a.Reemplazado=0
            AND d.Codigo='ORDEN_PAGO_JUDICIAL' AND d.Estado='A'
        ) OR EXISTS (SELECT 1 FROM Cuentas.PagoJudicial WHERE Evidencia=:hash)
    """),
            {"hash": datos.evidencia_sha256, "cliente": origen["IdCliente"]},
        ).scalar_one_or_none()
        is not None
    ):
        raise problema(
            409,
            "EVIDENCIA_INVALIDA",
            "Se requiere una instrucción judicial vigente y no utilizada.",
        )
    nucleo.verificar_operable(conn, datos.id_cuenta_destino, "C", CODIGO_CANAL)
    actividades.verificar(
        conn,
        agencia,
        TIPO_TRANSACCION,
        lambda: actividades.subproducto_de_cuenta(conn, id_cuenta),
    )
    return Plan(
        {
            **datos.model_dump(mode="json", by_alias=True),
            "idCuentaOrigen": id_cuenta,
            "idRetencion": id_retencion,
            "pagadoAnterior": str(fila["MontoPagado"]),
            "monto": str(monto),
        },
        {
            "estado": fila["Estado"],
            "remanente": str(restante),
            "montoPagado": str(fila["MontoPagado"]),
        },
        {
            "estado": "Ejecutada"
            if fila["MontoSolicitado"] == fila["MontoPagado"] + monto
            else "Activa",
            "remanente": str(restante - monto),
            "montoPagado": str(fila["MontoPagado"] + monto),
            "pendienteOrden": str(
                fila["MontoSolicitado"] - fila["MontoPagado"] - monto
            ),
            **datos.model_dump(mode="json", by_alias=True),
        },
        _version(fila),
    )


def _objetivo(objetivo: Objetivo) -> tuple[int, int, str]:
    if objetivo.agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    origen, retencion = map(int, objetivo.id.split(":"))
    return origen, retencion, objetivo.agencia


def _version(fila: dict) -> str:
    valor = f"{fila['Estado']}:{fila['Monto']}:{fila['FechaInicio']}:{fila['FechaFin']}:{fila['MontoPagado']}:{fila['MontoSolicitado']}:{fila.get('IdEventoBloqueo')}"
    return sha256(valor.encode()).hexdigest()


def _configuracion(conn: Connection):
    canal = id_canal(conn, CODIGO_CANAL)
    tipo = nucleo.tipo_configurado(conn, TIPO_TRANSACCION)
    cfg = configuracion_canal(
        conn, TIPO_TRANSACCION, canal, CODIGO_CANAL, sin_jornada=True
    )
    if tipo["Naturaleza"] != "D" or not tipo["AfectaSaldo"] or cfg.asiento != PLANTILLA:
        raise problema(
            503, "PAGO_JUDICIAL_NO_CONFIGURADO", "Falta configurar el pago judicial."
        )
    return canal, cfg


class PagoRetencion:
    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        # E0-08 compara versión antes de aplicar. Los bloqueos de cuentas se toman
        # juntos, en orden, durante la revalidación del plan.
        origen, retencion, agencia = _objetivo(objetivo)
        fila = (
            conn.execute(
                text("""
                SELECT r.Estado,r.Monto,r.MontoPagado,r.MontoSolicitado,r.IdEventoBloqueo,r.FechaInicio,r.FechaFin
                FROM Cuentas.Retencion r JOIN Cuentas.Cuenta c ON c.IdCuenta=r.IdCuenta
                WHERE r.IdCuenta=:origen AND r.IdRetencion=:retencion AND c.IdAgencia=:agencia
            """),
                {"origen": origen, "retencion": retencion, "agencia": agencia},
            )
            .mappings()
            .one_or_none()
        )
        if fila is None:
            raise problema(
                404, "RETENCION_NO_ENCONTRADA", "La retención no existe en esta cuenta."
            )
        return _version(dict(fila))

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict, hoy: date
    ) -> Plan:
        _, fecha = retenciones.fecha_contable(conn, nucleo.reloj(conn))
        plan = preparar_pago_interno(
            conn,
            *_objetivo(objetivo),
            PagoJudicialInterno.model_validate(contenido["datos"]),
            fecha,
        )
        _configuracion(conn)
        if contabilidad.obtener_plantilla(conn, PLANTILLA, fecha) is None:
            raise problema(
                503,
                "PAGO_JUDICIAL_NO_CONFIGURADO",
                "Falta la plantilla de pago judicial.",
            )
        return Plan(
            plan.contenido | {"actor": contenido["actor"]},
            plan.antes,
            plan.despues,
            plan.version,
        )

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict,
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        if not conn.in_transaction():
            raise RuntimeError("El pago judicial requiere la transacción de E0-08.")
        origen, id_retencion, agencia = _objetivo(objetivo)
        datos = PagoJudicialInterno.model_validate(
            {
                k: contenido[k]
                for k in (
                    "medio",
                    "idCuentaDestino",
                    "referenciaJudicial",
                    "monto",
                    "evidenciaSha256",
                    "idClienteBeneficiario",
                )
            }
        )
        ahora = nucleo.reloj(conn)
        dia, fecha = retenciones.fecha_contable(conn, ahora)
        if bloquear_dia(conn, dia) is not None or not contabilidad.periodo_abierto(
            conn, fecha
        ):
            raise problema(409, "DIA_CERRADO", "La fecha contable no admite pagos.")
        plan = preparar_pago_interno(conn, origen, id_retencion, agencia, datos, fecha)
        monto = Decimal(plan.contenido["monto"])
        if plan.contenido["pagadoAnterior"] != contenido["pagadoAnterior"]:
            raise problema(
                409, "SOLICITUD_DESACTUALIZADA", "El importe retenido cambió."
            )
        if (
            plan.contenido["idClienteBeneficiario"]
            != contenido["idClienteBeneficiario"]
        ):
            raise problema(
                409,
                "SOLICITUD_DESACTUALIZADA",
                "Cambió el titular de la cuenta destino.",
            )
        destino = retenciones.cuenta(conn, datos.id_cuenta_destino, agencia)
        fila = retenciones.retencion(conn, id_retencion, origen)
        if fila["IdAsiento"] is None or not bloquear_numeracion(conn):
            raise problema(
                503,
                "PAGO_JUDICIAL_NO_DISPONIBLE",
                "Falta el asiento original o la numeración.",
            )
        _, restringido = retenciones._roles_originales(
            conn, fila["IdAsiento"], fila["Monto"]
        )
        capital_destino = cuenta_contable(
            conn, destino["IdSubProducto"], "CAPITAL", fecha
        )
        if restringido == capital_destino:
            raise problema(
                409,
                "MAPEO_RETENCION_INVALIDO",
                "Los auxiliares del pago deben ser distintos.",
            )
        canal, cfg = _configuracion(conn)
        n = numerar_transaccion(conn, ahora, cfg.prefijo, cfg.procesamiento)
        for _ in range(5):
            registro = token_hex(6).upper()
            if repository.buscar_por_registro_unico(conn, registro) is None:
                break
        else:
            raise problema(
                503,
                "NUMERACION_NO_DISPONIBLE",
                "No se pudo emitir el registro institucional.",
            )
        actor = contenido["actor"]
        tx = repository.insertar_transaccion(
            conn,
            {
                "numero_comprobante": n.numero_comprobante,
                "secuencial": n.secuencial,
                "registro_unico": registro,
                "numero_autorizacion": n.numero_autorizacion,
                "mti": "0200",
                "codigo_procesamiento": n.codigo_procesamiento,
                "stan": n.stan,
                "rrn": n.rrn,
                "tipo_operacion": "Normal",
                "tipo_transaccion": TIPO_TRANSACCION,
                "id_cuenta": origen,
                "id_cuenta_destino": datos.id_cuenta_destino,
                "id_canal": canal,
                "id_agencia": agencia,
                "id_jornada": None,
                "id_relacionada": None,
                "monto": monto,
                "codigo_pais": pais_agencia(conn, agencia),
                "fecha_hora": ahora,
                "codigo_respuesta": "00",
                "ip": None,
                "estado": "Completada",
                "creado_por": actor,
                "id_fecha_contable": dia,
            },
        )
        repository.vincular_solicitud(conn, tx, id_solicitud)
        conn.execute(
            text(
                "UPDATE Cuentas.Cuenta SET SaldoRetenido=SaldoRetenido-:monto WHERE IdCuenta=:origen"
            ),
            {"monto": monto, "origen": origen},
        )
        repository.aplicar_movimiento_cuenta(conn, tx, origen, "D", None, monto, dia)
        repository.aplicar_movimiento_cuenta(
            conn, tx, datos.id_cuenta_destino, "C", None, monto, dia
        )
        try:
            asiento = generar_asiento(
                conn,
                OperacionContable(
                    PLANTILLA,
                    f"{CODIGO}:{id_solicitud}",
                    agencia,
                    dia,
                    actor,
                    ahora,
                    {"PRINCIPAL": monto},
                    id_transaccion=tx,
                    cuentas_por_rol={
                        ("PRODUCTO", "RESTRINGIDO"): restringido,
                        ("CONTRAPRODUCTO", "CAPITAL"): capital_destino,
                    },
                ),
            )
        except ErrorContable as error:
            raise problema(
                409,
                "CONTABILIZACION_RETENCION_RECHAZADA",
                "No se pudo contabilizar el pago.",
            ) from error
        if retenciones._roles_originales(conn, asiento, monto) != (
            restringido,
            capital_destino,
        ):
            raise problema(
                409,
                "ASIENTO_RETENCION_INVALIDO",
                "El asiento del pago no usa los auxiliares autorizados.",
            )
        conn.execute(
            text("""
            UPDATE Cuentas.Retencion
            SET MontoPagado=MontoPagado+:pago,
                Estado=CASE WHEN MontoPagado+:pago=MontoSolicitado THEN 'Ejecutada' ELSE 'Activa' END
            WHERE IdRetencion=:retencion AND Estado='Activa' AND MontoPagado=:antes
                AND MontoPagado+:pago<=Monto;
            IF @@ROWCOUNT<>1 THROW 51000,'Retencion modificada',1;
            INSERT Cuentas.PagoJudicial(IdSolicitud,IdRetencion,IdTransaccion,IdAsiento,Monto,Evidencia,IdBeneficiario,IdDestino)
            VALUES (:solicitud,:retencion,:tx,:asiento,:pago,:hash,:cliente,:destino);
        """),
            {
                "solicitud": id_solicitud,
                "tx": tx,
                "pago": monto,
                "antes": fila["MontoPagado"],
                "hash": datos.evidencia_sha256,
                "cliente": datos.id_cliente_beneficiario,
                "destino": datos.id_cuenta_destino,
                "asiento": asiento,
                "retencion": id_retencion,
            },
        )


OPERACION = Operacion(
    CODIGO,
    "Retencion",
    "cooperativa",
    frozenset({"CUMPLIMIENTO"}),
    PERMISO_APROBAR,
    PagoRetencion(),
    tabla_auditada="Cuentas.Retencion",
    evento_ejecucion="CTA_RETENCION_EJECUTADA",
    solicitud_directa=False,
    permiso_ejecucion=PERMISO,
    codigos_excluyentes=frozenset({"CTA-LIBERACION"}),
)
