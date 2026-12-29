"""Avance reanudable de una etapa de cierre, comprometido con cada lote."""

from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from typing import Literal

from sqlalchemy import Connection, Engine, text

from app.core.api.errors import problema
from app.core.config.logs import trace_id_actual
from app.core.database.entidad import actual

_BLOQUEO = text("""
    SET NOCOUNT ON;
    DECLARE @recurso nvarchar(255) = CONCAT(N'Contabilidad.CierreLote:',
        CAST(:entidad AS smallint), N':', CAST(:dia AS int));
    DECLARE @resultado int;
    EXEC @resultado=sys.sp_getapplock @Resource=@recurso, @LockMode='Exclusive',
        @LockOwner='Transaction', @LockTimeout=0;
    SELECT @resultado;
""")
_ESTADO_CIERRE = text("""
    SELECT Estado FROM Contabilidad.CierreDiario WITH (HOLDLOCK)
    WHERE IdEntidad=:entidad AND IdFechaContable=:dia
""")
_AVANCE = text("""
    SELECT UltimaClave,Procesados,Completa FROM Contabilidad.CierreDiarioEtapa WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND IdFechaContable=:dia AND Etapa=:etapa
""")
_CONFIRMAR = text("""
    UPDATE Contabilidad.CierreDiarioEtapa
    SET UltimaClave=:cursor, Procesados=Procesados+:cantidad, Completa=:completa,
        UltimoAvanceUTC=SYSUTCDATETIME(), UltimoTraceId=:traza
    WHERE IdEntidad=:entidad AND IdFechaContable=:dia AND Etapa=:etapa;
    IF @@ROWCOUNT=0
        INSERT Contabilidad.CierreDiarioEtapa
            (IdEntidad,IdFechaContable,Etapa,UltimaClave,Procesados,Completa,UltimoTraceId)
        VALUES (:entidad,:dia,:etapa,:cursor,:cantidad,:completa,:traza);
""")


@dataclass(frozen=True, slots=True)
class Avance:
    ultima_clave: int
    cantidad: int
    completa: bool


@dataclass(frozen=True, slots=True)
class ResultadoLote:
    estado: Literal["OCUPADO", "PENDIENTE", "COMPLETA"]
    procesados: int


def procesar_lote(
    motor: Engine,
    id_dia: int,
    etapa: str,
    aplicar: Callable[[Connection, int, int], Avance],
    *,
    limite: int = 250,
) -> ResultadoLote:
    """Aplica un lote de una etapa registrada y guarda el cursor en el mismo commit.

    El adaptador lee claves crecientes de un corte estable y escribe únicamente con
    la conexión entregada. La publicación del cierre corresponde al orquestador.
    """
    if not 1 <= limite <= 1000:
        raise ValueError("El tamaño del lote debe estar entre 1 y 1000.")
    datos = {"entidad": actual().id, "dia": id_dia, "etapa": etapa}
    with motor.begin() as conn:
        bloqueo = conn.execute(_BLOQUEO, datos).scalar_one()
        if bloqueo == -1:
            return ResultadoLote("OCUPADO", 0)
        if bloqueo < 0:
            raise problema(
                503, "CIERRE_LOTE_NO_DISPONIBLE", "No se pudo reservar el lote."
            )

        inicio = monotonic()
        if conn.execute(_ESTADO_CIERRE, datos).scalar_one_or_none() != "EN_CIERRE":
            raise problema(
                409, "CIERRE_NO_INICIADO", "La fecha debe estar reservada para cierre."
            )
        anterior = conn.execute(_AVANCE, datos).one_or_none()
        if anterior is not None and anterior.Completa:
            return ResultadoLote("COMPLETA", anterior.Procesados)
        cursor = anterior.UltimaClave if anterior else 0
        avance = aplicar(conn, cursor, limite)
        if (
            not (0 <= avance.cantidad <= limite)
            or (
                avance.cantidad == 0
                and (not avance.completa or avance.ultima_clave != cursor)
            )
            or (avance.cantidad > 0 and avance.ultima_clave <= cursor)
        ):
            raise RuntimeError(
                "El avance del lote no coincide con su cursor y cantidad."
            )
        if monotonic() - inicio >= 10:
            raise problema(
                503,
                "CIERRE_LOTE_LENTO",
                "El lote excedió el presupuesto y se revirtió.",
            )

        conn.execute(
            _CONFIRMAR,
            {
                **datos,
                "cursor": avance.ultima_clave,
                "cantidad": avance.cantidad,
                "completa": avance.completa,
                "traza": (trace_id_actual.get() or "")[:64],
            },
        )
        total = (anterior.Procesados if anterior else 0) + avance.cantidad
        return ResultadoLote("COMPLETA" if avance.completa else "PENDIENTE", total)
