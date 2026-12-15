"""Reserva durable del resultado externo; el asiento es el cierre de la orden."""

from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.modules.aprobaciones.identidad import Actor
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.interbancarias import auxiliar, finanzas, ordenes
from app.modules.interbancarias.configuracion import Configuracion, incompleta
from app.modules.interbancarias.contratos import ResultadoAceptado, ResultadoOrden
from app.modules.interbancarias.lotes import OPERAR

MAX_INTENTOS = 8


def solicitar(
    conn: Connection,
    actor: Actor,
    agencia: str,
    id_orden: int,
    clave: str,
    datos: ResultadoOrden,
) -> ResultadoAceptado:
    ordenes.exigir(actor, agencia, OPERAR)
    orden = ordenes.buscar_orden(conn, actor.organizacion, agencia, id_orden)
    anterior = obtener(conn, id_orden)
    if anterior is not None:
        if (
            anterior["Clave"],
            anterior["Resultado"],
            anterior["Referencia"],
            anterior["Motivo"],
        ) != (
            clave,
            datos.resultado,
            datos.referencia,
            datos.motivo,
        ):
            raise problema(
                409, "RESULTADO_YA_REGISTRADO", "Existe otro resultado para esta orden."
            )
        estado = anterior["Estado"]
        if estado == "Revision":
            conn.execute(
                text("""
                UPDATE Transacciones.InterbancariaResultado
                SET Estado='Pendiente',Intentos=0,ProximaUtc=SYSUTCDATETIME(),UltimoError=NULL
                WHERE IdOrden=:id
                """),
                {"id": id_orden},
            )
            ordenes._evento(
                conn,
                actor.organizacion,
                agencia,
                id_orden,
                "TIB_RESULTADO_REACTIVADO",
                "Enviada",
                "Enviada",
                actor.sujeto,
                anterior["Correlacion"],
            )
            estado = "Pendiente"
        return ResultadoAceptado(id_orden=id_orden, estado=estado)
    if orden["Estado"] != "Enviada":
        raise problema(
            409,
            "ORDEN_NO_ENVIADA",
            "La orden debe estar enviada para registrar un resultado.",
        )
    if (
        datos.motivo is not None
        and conn.scalar(
            text(
                "SELECT 1 FROM Catalogo.InterbancariaMotivoRechazo WITH(HOLDLOCK) WHERE Codigo=:codigo AND Activo=1"
            ),
            {"codigo": datos.motivo},
        )
        != 1
    ):
        raise problema(
            422, "MOTIVO_RECHAZO_INVALIDO", "Seleccione un código de rechazo vigente."
        )
    correlacion = uuid4()
    conn.execute(
        text("""
        INSERT Transacciones.InterbancariaResultado
          (IdOrden,IdOrganizacion,IdAgencia,Clave,Resultado,Referencia,Motivo,Actor,IdActor,Correlacion)
        VALUES (:id,:org,:agencia,:clave,:resultado,:referencia,:motivo,:actor,:id_actor,:corr)
        """),
        datos.model_dump()
        | {
            "id": id_orden,
            "org": actor.organizacion,
            "agencia": agencia,
            "actor": actor.sujeto,
            "id_actor": actor.id_interno,
            "clave": clave,
            "corr": str(correlacion),
        },
    )
    ordenes._evento(
        conn,
        actor.organizacion,
        agencia,
        id_orden,
        "TIB_RESULTADO_RECIBIDO",
        "Enviada",
        "Enviada",
        actor.sujeto,
        correlacion,
        datos.motivo,
    )
    return ResultadoAceptado(id_orden=id_orden, estado="Pendiente")


def obtener(conn: Connection, id_orden: int):
    return (
        conn.execute(
            text(
                "SELECT * FROM Transacciones.InterbancariaResultado WHERE IdOrden=:id"
            ),
            {"id": id_orden},
        )
        .mappings()
        .one_or_none()
    )


def liquidar(conn: Connection, orden, resultado) -> None:
    fecha = finanzas.fecha_operacion(conn)
    org, agencia, id_orden = (
        orden["IdOrganizacion"],
        orden["IdAgencia"],
        orden["IdOrden"],
    )
    id_aux = auxiliar.cuenta(conn, org, agencia, orden["FechaAlta"])
    if id_aux is None:
        raise incompleta()
    datos = {
        "org": org,
        "agencia": agencia,
        "fecha": fecha.fecha,
        "id": id_orden,
        "aux": id_aux,
    }
    cfg = (
        conn.execute(
            text("""
        SELECT TOP(1) c.CodigoTipo,c.CodigoCanal,c.CodigoPlantilla,canal.IdCanal
        FROM Transacciones.InterbancariaConfiguracion c WITH(HOLDLOCK)
        JOIN Canal.Canal canal ON canal.CodigoCanal=c.CodigoCanal
        WHERE c.IdOrganizacion=:org AND c.IdAgencia=:agencia AND c.Hito='I02' AND c.VigenciaDesde<=:fecha
        ORDER BY c.VigenciaDesde DESC
        """),
            datos,
        )
        .mappings()
        .one_or_none()
    )
    alta = conn.scalar(
        text("""
        SELECT SUM(CASE m.TipoMovimiento WHEN 'CREDITO' THEN m.Monto ELSE -m.Monto END)
        FROM Transacciones.InterbancariaEfecto e
        JOIN Contabilidad.MovimientosContables m ON m.IdAsientoContable=e.IdAsiento
        WHERE e.IdOrden=:id AND e.Etapa='Alta' AND m.IdCuentaContable=:aux AND m.IdAgencia=:agencia
        """),
        datos,
    )
    if cfg is None or alta != orden["Principal"]:
        raise incompleta()
    configuracion = Configuracion(
        cfg["CodigoTipo"], cfg["CodigoCanal"], cfg["IdCanal"], cfg["CodigoPlantilla"]
    )
    corr = resultado["Correlacion"]
    asiento = generar_asiento(
        conn,
        OperacionContable(
            codigo_plantilla=configuracion.plantilla,
            clave_evento=f"TIB:{corr}:I02",
            id_agencia=agencia,
            id_fecha_contable=fecha.id_dia,
            id_usuario=resultado["IdActor"],
            fecha_hora=fecha.ahora,
            importes={"PRINCIPAL": orden["Principal"]},
        ),
    )
    neto = conn.scalar(
        text("""
        SELECT SUM(CASE TipoMovimiento WHEN 'CREDITO' THEN Monto ELSE -Monto END)
        FROM Contabilidad.MovimientosContables
        WHERE IdAsientoContable=:asiento AND IdCuentaContable=:aux AND IdAgencia=:agencia
        """),
        datos | {"asiento": asiento},
    )
    if neto != -orden["Principal"]:
        raise incompleta()
    ordenes._efecto(
        conn, org, agencia, id_orden, "Cierre", "I02", fecha.id_dia, None, asiento, corr
    )
    ordenes._transicion(
        conn,
        orden,
        "Confirmada",
        resultado["Actor"],
        "TIB_ORDEN_ESTADO",
        "LIQUIDACION_CONTABILIZADA",
        previo="Enviada",
        fecha=fecha.id_dia,
        corr=corr,
    )


def procesar(engine: Engine, org: str) -> tuple[int, int]:
    with engine.connect() as conn:
        pendientes = (
            conn.execute(
                text("""
            SELECT TOP(25) IdOrden,IdAgencia,Intentos FROM Transacciones.InterbancariaResultado
            WHERE IdOrganizacion=:org AND Estado='Pendiente' AND ProximaUtc<=SYSUTCDATETIME()
            ORDER BY ProximaUtc,IdOrden
            """),
                {"org": org},
            )
            .mappings()
            .all()
        )
    aplicados = errores = 0
    for candidato in pendientes:
        try:
            with engine.begin() as conn:
                aplicado = aplicar(conn, org, candidato)
            aplicados += aplicado
        except (HTTPException, ErrorContable, SQLAlchemyError) as error:
            with engine.begin() as conn:
                registrar_fallo(conn, org, candidato, error)
            errores += 1
    return aplicados, errores


def aplicar(conn: Connection, org: str, candidato) -> bool:
    id_orden, agencia = candidato["IdOrden"], candidato["IdAgencia"]
    orden = ordenes.buscar_orden(conn, org, agencia, id_orden)
    resultado = obtener(conn, id_orden)
    if (
        resultado is None
        or resultado["Estado"] != "Pendiente"
        or resultado["Intentos"] != candidato["Intentos"]
    ):
        return False
    if orden["Estado"] != "Enviada":
        raise problema(409, "ORDEN_NO_ENVIADA", "El resultado requiere revisión.")
    if resultado["Resultado"] == "Confirmada":
        liquidar(conn, orden, resultado)
    else:
        ordenes.compensar(
            conn,
            orden,
            "Rechazada",
            resultado["Actor"],
            resultado["IdActor"],
            resultado["Correlacion"],
            "Enviada",
            resultado["Motivo"],
        )
        if orden["Comision"] or orden["Impuesto"]:
            ordenes._evento(
                conn,
                org,
                agencia,
                id_orden,
                "TIB_COBRO_HISTORICO_REVISION",
                "Rechazada",
                "Rechazada",
                "sistema",
                resultado["Correlacion"],
                "POLITICA_COBRO_PENDIENTE",
            )
    conn.execute(
        text(
            "UPDATE Transacciones.InterbancariaResultado SET Estado='Hecho',UltimoError=NULL WHERE IdOrden=:id"
        ),
        {"id": id_orden},
    )
    return True


def registrar_fallo(conn: Connection, org: str, candidato, error: Exception) -> None:
    id_orden, agencia = candidato["IdOrden"], candidato["IdAgencia"]
    ordenes.buscar_orden(conn, org, agencia, id_orden)
    fila = obtener(conn, id_orden)
    if (
        fila is None
        or fila["Estado"] != "Pendiente"
        or fila["Intentos"] != candidato["Intentos"]
    ):
        return
    intentos = fila["Intentos"] + 1
    estado = "Revision" if intentos >= MAX_INTENTOS else "Pendiente"
    codigo = type(error).__name__
    conn.execute(
        text("""
        UPDATE Transacciones.InterbancariaResultado
        SET Intentos=:intentos, Estado=:estado, UltimoError=:codigo,
            ProximaUtc=DATEADD(second,:espera,SYSUTCDATETIME())
        WHERE IdOrden=:id
        """),
        {
            "intentos": intentos,
            "estado": estado,
            "codigo": codigo,
            "espera": min(60 * (2**intentos), 3600),
            "id": id_orden,
        },
    )
    ordenes._evento(
        conn,
        org,
        agencia,
        id_orden,
        "TIB_RESULTADO_FALLO",
        "Enviada",
        "Enviada",
        "sistema",
        fila["Correlacion"],
        codigo,
    )
