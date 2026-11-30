from calendar import isleap
from datetime import date, datetime, timedelta
from importlib import import_module
from typing import Any

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.operador import auditar

_RELOJ = "CONVERT(datetime2(7), SWITCHOFFSET(SYSDATETIMEOFFSET(), '-05:00'))"
_DIAS = ("Lunes", "Martes", "Miercoles", "Jueves", "Viernes", "Sabado", "Domingo")


def _ahora(conn: Connection) -> datetime:
    return conn.execute(text("SELECT " + _RELOJ)).scalar_one()


def _limites(anio: int) -> dict[str, date]:
    return {"inicio": date(anio, 1, 1), "fin": date(anio + 1, 1, 1)}


def _estado(conn: Connection, anio: int) -> tuple[int, int]:
    dias, periodos, invalidos = conn.execute(
        text("""
            SELECT (SELECT COUNT(*) FROM Contabilidad.FechaContable
                    WHERE Fecha >= :inicio AND Fecha < :fin),
                   (SELECT COUNT(*) FROM Contabilidad.PeriodoContable WHERE Anio = :anio),
                   (SELECT COUNT(*) FROM Contabilidad.PeriodoContable
                    WHERE Anio = :anio AND Mes NOT BETWEEN 1 AND 12)
        """),
        {**_limites(anio), "anio": anio},
    ).one()
    return dias, periodos if not invalidos else -1


def _incompleto():
    return problema(
        409, "CALENDARIO_INCOMPLETO", "El año tiene días o períodos incompletos."
    )


def _sin_configuracion():
    return problema(
        409,
        "CONFIGURACION_CALENDARIO_FALTANTE",
        "Falta confirmar la cobertura de feriados o la hora de corte del año.",
    )


def consultar_anual(conn: Connection, anio: int) -> dict[str, Any]:
    filas = (
        conn.execute(
            text("""
            SELECT f.IdFechaContable AS id_fecha_contable, f.Fecha AS fecha,
                   f.EsDiaContable AS es_dia_contable, f.EsFeriado AS es_feriado,
                   f.EsFinDeSemana AS es_fin_de_semana, f.HoraCorte AS hora_corte,
                   f.EstadoDia AS estado_dia, f.CerradoPor AS cerrado_por,
                   f.FechaCierre AS fecha_cierre, f.IdFeriado AS id_feriado,
                   h.Nombre AS nombre_feriado
            FROM Contabilidad.FechaContable f
            LEFT JOIN Contabilidad.Feriado h ON h.IdFeriado = f.IdFeriado
            WHERE f.Fecha >= :inicio AND f.Fecha < :fin ORDER BY f.Fecha
        """),
            _limites(anio),
        )
        .mappings()
        .all()
    )
    if not filas:
        raise problema(404, "CALENDARIO_NO_EXISTE", "El calendario del año no existe.")
    inicio = date(anio, 1, 1)
    if len(filas) != 365 + isleap(anio) or any(
        fila["fecha"] != inicio + timedelta(days=i) for i, fila in enumerate(filas)
    ):
        raise _incompleto()
    return {
        "anio": anio,
        "dias": [dict(fila) for fila in filas],
        "aviso_calendario_siguiente": aviso_calendario_siguiente(conn),
    }


def aviso_calendario_siguiente(conn: Connection) -> bool:
    hoy = _ahora(conn).date()
    siguiente = hoy.year + 1
    return hoy.month >= 11 and _estado(conn, siguiente) != (365 + isleap(siguiente), 12)


def consultar_periodos(conn: Connection, anio: int) -> list[dict[str, Any]]:
    filas = (
        conn.execute(
            text("""
            SELECT IdPeriodoContable AS id_periodo_contable, Anio AS anio, Mes AS mes,
                   Estado AS estado, FechaCierre AS fecha_cierre, CerradoPor AS cerrado_por
            FROM Contabilidad.PeriodoContable WHERE Anio = :anio ORDER BY Mes
        """),
            {"anio": anio},
        )
        .mappings()
        .all()
    )
    if not filas:
        raise problema(404, "CALENDARIO_NO_EXISTE", "Los períodos del año no existen.")
    if [fila["mes"] for fila in filas] != list(range(1, 13)):
        raise _incompleto()
    return [dict(fila) for fila in filas]


def feriados_efectivos(conn: Connection, anio: int) -> dict[date, int] | None:
    """Consulta E1-11 cuando está instalado, con cobertura anual confirmada."""
    modulo = "app.modules.parametros.feriados"
    try:
        proveedor = import_module(modulo)
    except ModuleNotFoundError as exc:
        if exc.name != modulo:
            raise
        return None
    return proveedor.feriados_efectivos(conn, anio)


def _parametros_dias(
    conn: Connection, anio: int, dias: int, ahora: datetime, feriados: dict[date, int]
):
    fechas = [date(anio, 1, 1) + timedelta(days=i) for i in range(dias)]
    vigencias = conn.execute(
        text("""
            SELECT v.VigenciaDesde, v.VigenciaHasta, TRY_CONVERT(time(7), v.Valor)
            FROM Parametros.Parametro p WITH (HOLDLOCK)
            JOIN Parametros.ParametroValor v WITH (HOLDLOCK) ON v.IdParametro = p.IdParametro
            WHERE p.Clave = 'CON_HORA_CORTE' AND p.TipoDato = 'Hora' AND p.Estado = 'A'
              AND v.VigenciaDesde <= :fin
              AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta > :inicio)
        """),
        {"inicio": fechas[0], "fin": fechas[-1]},
    ).all()
    parametros = []
    for fecha in fechas:
        cortes = [
            hora
            for desde, hasta, hora in vigencias
            if desde <= fecha and (hasta is None or fecha < hasta)
        ]
        if (
            len(cortes) != 1
            or cortes[0] is None
            or cortes[0].second
            or cortes[0].microsecond
        ):
            raise _sin_configuracion()
        parametros.append(
            {
                "fecha": fecha,
                "numero": fecha.isoweekday(),
                "nombre": _DIAS[fecha.weekday()],
                "feriado": fecha in feriados,
                "id_feriado": feriados.get(fecha),
                "registro": ahora,
                "corte": cortes[0],
            }
        )
    return parametros


def generar_anual(
    conn: Connection, anio: int, usuario: Usuario, ip: str
) -> dict[str, int]:
    with (
        auditar(
            "CON_CALENDARIO_GENERADO",
            "Contabilidad.FechaContable",
            usuario,
            ip,
            f"anio={anio}",
            str(anio),
        ) as auditoria,
        conn.begin(),
    ):
        ahora = _ahora(conn)
        if anio != ahora.year + 1:
            raise problema(
                409, "ANIO_NO_GENERABLE", "Solo se puede generar el siguiente año."
            )
        bloqueo = conn.execute(
            text("""
                DECLARE @resultado int;
                EXEC @resultado = sys.sp_getapplock @Resource=:recurso,
                    @LockMode='Exclusive', @LockOwner='Transaction', @LockTimeout=5000;
                SELECT @resultado;
            """),
            {"recurso": f"Contabilidad.Calendario:{anio}"},
        ).scalar_one()
        if bloqueo < 0:
            raise problema(
                409, "CALENDARIO_OCUPADO", "La generación del calendario está ocupada."
            )

        dias = 365 + isleap(anio)
        estado = _estado(conn, anio)
        if estado == (dias, 12):
            raise problema(409, "CALENDARIO_EXISTENTE", "El calendario ya existe.")
        if estado != (0, 0):
            raise _incompleto()

        feriados = feriados_efectivos(conn, anio)
        if feriados is None or any(
            fecha.year != anio or id_ <= 0 for fecha, id_ in feriados.items()
        ):
            raise _sin_configuracion()
        conn.execute(
            text("""
                INSERT Contabilidad.FechaContable
                    (Fecha, NumeroDiaSemana, NombreDiaSemana, EsFeriado, IdFeriado,
                     FechaRegistro, HoraCorte, EstadoDia)
                VALUES (:fecha, :numero, :nombre, :feriado, :id_feriado,
                        :registro, :corte, 'ABIERTO')
            """),
            _parametros_dias(conn, anio, dias, ahora, feriados),
        )
        conn.execute(
            text(
                "INSERT Contabilidad.PeriodoContable (Anio, Mes, Estado) VALUES (:anio, :mes, 'ABIERTO')"
            ),
            [{"anio": anio, "mes": mes} for mes in range(1, 13)],
        )
        resultado = {"anio": anio, "dias_generados": dias, "periodos_generados": 12}
        auditoria.confirmar(conn, cambios=resultado)
        return resultado
