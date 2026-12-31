"""Avance reanudable de una etapa de cierre, comprometido con cada lote."""

from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from typing import Any, Literal

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema
from app.core.config.logs import trace_id_actual
from app.core.database.entidad import actual
from app.core.database.session_scope import sesion_sql_acotada
from app.modules.contabilidad import cierre_diario_repository, repository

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
_ETAPAS = text("""
    SELECT Etapa, Completa FROM Contabilidad.CierreDiarioEtapa
    WHERE IdEntidad=:entidad AND IdFechaContable=:dia
""")
_PUBLICAR = text("""
    UPDATE Contabilidad.CierreDiario
    SET Estado='CERRADO', FechaCierre=SYSUTCDATETIME(), CerradoPor=:actor,
        NumeroAsientos=:numero_asientos, TotalDebitos=:total_debitos,
        TotalCreditos=:total_creditos
    WHERE IdEntidad=:entidad AND IdFechaContable=:dia AND Estado='EN_CIERRE'
""")
_CIERRE_PUBLICADO = text("""
    SELECT FechaCierre AS fecha_cierre, NumeroAsientos AS numero_asientos,
           TotalDebitos AS total_debitos, TotalCreditos AS total_creditos
    FROM Contabilidad.CierreDiario
    WHERE IdEntidad=:entidad AND IdFechaContable=:dia AND Estado='CERRADO'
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


def _datos_dia(id_dia: int) -> dict[str, int]:
    entidad = actual()
    if entidad is None or not entidad.activa:
        raise problema(403, "ENTIDAD_NO_RESUELTA", "No hay una entidad activa.")
    return {"entidad": entidad.id, "dia": id_dia}


def _tomar_lote(conn: Connection, datos: dict[str, Any]) -> bool:
    bloqueo = conn.execute(_BLOQUEO, datos).scalar_one()
    if bloqueo == -1:
        return False
    if bloqueo < 0:
        raise problema(503, "CIERRE_LOTE_NO_DISPONIBLE", "No se pudo reservar el lote.")
    return True


def _verificar_duracion(inicio: float) -> None:
    if monotonic() - inicio >= 10:
        raise problema(
            503, "CIERRE_LOTE_LENTO", "El lote excedió el presupuesto y se revirtió."
        )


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
    datos = {**_datos_dia(id_dia), "etapa": etapa}
    try:
        with (
            motor.connect() as conn,
            sesion_sql_acotada(conn, sentencia_segundos=7, bloqueo_milisegundos=2000),
            conn.begin(),
        ):
            if not _tomar_lote(conn, datos):
                return ResultadoLote("OCUPADO", 0)

            inicio = monotonic()
            if conn.execute(_ESTADO_CIERRE, datos).scalar_one_or_none() != "EN_CIERRE":
                raise problema(
                    409,
                    "CIERRE_NO_INICIADO",
                    "La fecha debe estar reservada para cierre.",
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
            _verificar_duracion(inicio)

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
            _verificar_duracion(inicio)
            total = (anterior.Procesados if anterior else 0) + avance.cantidad
            return ResultadoLote("COMPLETA" if avance.completa else "PENDIENTE", total)
    except DBAPIError as exc:
        args = getattr(exc.orig, "args", ())
        if args and (args[0] in {"HYT00", "HYT01"} or "(1222)" in str(exc.orig)):
            raise problema(
                503,
                "CIERRE_LOTE_LENTO",
                "El lote excedió la espera de SQL y se revirtió.",
            ) from None
        raise


def publicar_cierre(
    conn: Connection, id_dia: int, etapas: frozenset[str], actor: int
) -> dict[str, Any]:
    """Publica totales de un calendario cerrado por lotes, dentro de la auditoría del llamador."""
    if not conn.in_transaction() or not etapas:
        raise ValueError("La publicación requiere una transacción y etapas definidas.")
    datos = _datos_dia(id_dia)
    if not _tomar_lote(conn, datos):
        raise problema(
            409, "CIERRE_LOTE_OCUPADO", "Una etapa todavía está en ejecución."
        )

    registradas = dict(conn.execute(_ETAPAS, datos).tuples().all())
    if set(registradas) != etapas or not all(registradas.values()):
        raise problema(
            409, "CIERRE_ETAPAS_PENDIENTES", "Hay etapas pendientes de cierre."
        )

    publicado = conn.execute(_CIERRE_PUBLICADO, datos).mappings().one_or_none()
    if publicado is not None:
        return dict(publicado)

    # Conserva el orden de adquisición de cierres y transacciones que fijan fecha.
    repository.bloquear_dia_contable(conn, id_dia)
    repository.bloquear_contabilizacion(conn)
    if conn.execute(_ESTADO_CIERRE, datos).scalar_one_or_none() != "EN_CIERRE":
        raise problema(409, "CIERRE_NO_INICIADO", "La fecha no está en cierre.")
    totales = cierre_diario_repository.totales_del_dia(conn, id_dia)
    if totales["total_debitos"] != totales["total_creditos"]:
        raise problema(409, "CIERRE_DESCUADRADO", "Los saldos del día no cuadran.")
    conn.execute(_PUBLICAR, {**datos, **totales, "actor": actor})
    return dict(conn.execute(_CIERRE_PUBLICADO, datos).mappings().one())
