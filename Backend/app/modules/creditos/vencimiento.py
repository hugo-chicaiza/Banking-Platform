from datetime import date, timedelta
from uuid import uuid4

from sqlalchemy import Connection, text
from sqlalchemy.engine import RowMapping

from app.core.database.db import get_engine
from app.core.tareas.ejecutor import Conteo, TareaRechazada
from app.modules.aprobaciones.auditoria import ContextoAuditoria, encolar
from app.modules.parametros import general
from app.modules.parametros.service import hoy

CODIGO = "CRE_VENCER_APROBACIONES"
_TABLA = "Credito.CreditoSolicitud"
_LOTE = 200

# The prior automatic approval path stored its date in FechaResolucion.
_LEGADAS = text("""
    SELECT TOP(:lote) IdSolicitud,IdAgencia FROM Credito.CreditoSolicitud WITH (UPDLOCK,HOLDLOCK)
    WHERE Estado='APROBADA' AND FechaResolucion<CAST(:limite AS date)
    ORDER BY IdSolicitud
""")
_VERSIONADAS = text("""
    SELECT TOP(:lote) IdSolicitud,IdAgencia FROM Credito.CreditoSolicitud WITH (UPDLOCK,HOLDLOCK)
    WHERE Estado='APROBADA'
      AND (InicioVigenciaAprobacion<:limite OR
           (InicioVigenciaAprobacion IS NULL AND FechaResolucion<CAST(:limite AS date)))
    ORDER BY IdSolicitud
""")
_VENCER = text("""
    UPDATE Credito.CreditoSolicitud SET Estado='VENCIDA'
    WHERE IdSolicitud=:id AND Estado='APROBADA';
    INSERT Credito.CreditoSolicitudHistorialEstado
        (IdSolicitud,Observacion,ModificadoPor,EstadoAnterior,EstadoNuevo,CodigoMotivo)
    VALUES(:id,N'Vigencia de aprobacion agotada',0,'APROBADA','VENCIDA','APROBACION_VENCIDA');
""")


def fecha_limite(conn: Connection, fecha: date) -> date:
    dias = general.valor(conn, "CRE_VIGENCIA_APROBACION", fecha)
    if type(dias) is not int or not 1 <= dias <= 36500:
        raise TareaRechazada("La vigencia de aprobacion no esta configurada.")
    return fecha - timedelta(days=dias)


def _candidatas(conn: Connection, limite: date) -> list[RowMapping]:
    versionadas = conn.execute(
        text("""
        SELECT COL_LENGTH(N'Credito.CreditoSolicitud',N'InicioVigenciaAprobacion')
    """)
    ).scalar()
    consulta = _VERSIONADAS if versionadas is not None else _LEGADAS
    return list(conn.execute(consulta, {"limite": limite, "lote": _LOTE}).mappings())


def vencer_lote(conn: Connection, limite: date, contexto: ContextoAuditoria) -> int:
    filas = _candidatas(conn, limite)
    for fila in filas:
        id_ = int(fila["IdSolicitud"])
        conn.execute(_VENCER, {"id": id_})
        encolar(
            conn,
            "CRE_APROBACION_VENCIDA",
            None,
            id_,
            fila["IdAgencia"],
            contexto,
            {"estadoAnterior": "APROBADA", "estado": "VENCIDA"},
            tabla=_TABLA,
            objetivo=str(id_),
        )
    return len(filas)


def ejecutar() -> Conteo:
    motor = get_engine("cooperativa")
    fecha = hoy()
    contexto = ContextoAuditoria(correlacion=uuid4().hex, canal="TAREA")
    with motor.connect() as conn:
        limite = fecha_limite(conn, fecha)
    total = 0
    while True:
        with motor.begin() as conn:
            cantidad = vencer_lote(conn, limite, contexto)
        total += cantidad
        if cantidad < _LOTE:
            return Conteo(procesados=total, modificados=total)
