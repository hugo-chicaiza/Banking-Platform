"""Reporte SIS-01: ejecución de tareas programadas (E8-08)."""

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import Connection, text

from app.core.security.auth import Usuario
from app.modules.reportes.definicion import Columna, Definicion, Filtro, registrar

_DESFASE_UTC = timedelta(hours=5)  # Ecuador: UTC-5

_SQL_EJECUCIONES = text(
    """
    SELECT e.*,
           t.Modulo
    FROM Sistema.TareaEjecucion AS e
    JOIN Sistema.Tarea AS t
      ON t.Codigo = e.Codigo
    WHERE (:codigo IS NULL OR e.Codigo = :codigo)
      AND (:resultado IS NULL OR e.Resultado = :resultado)
    ORDER BY e.IdEjecucion DESC
    """
)


def _a_utc(valor: Any) -> datetime | None:
    if not isinstance(valor, datetime):
        return None
    return valor.replace(tzinfo=UTC) if valor.tzinfo is None else valor


def fuente_tareas(
    conn: Connection, filtros: dict[str, Any], _usuario: Usuario
) -> list[dict[str, Any]]:
    """SIS-01: ejecuciones de tareas programadas filtradas por fecha, código y resultado."""
    desde: date = filtros["desde"]
    hasta: date = filtros["hasta"]
    utc_desde = datetime.combine(desde, time(), tzinfo=UTC) + _DESFASE_UTC
    utc_hasta = (
        datetime.combine(hasta + timedelta(days=1), time(), tzinfo=UTC) + _DESFASE_UTC
    )
    codigo = filtros.get("codigo")
    resultado = filtros.get("resultado")

    filas = (
        conn.execute(
            _SQL_EJECUCIONES,
            {
                "codigo": str(codigo).strip() if codigo else None,
                "resultado": resultado,
            },
        )
        .mappings()
        .all()
    )

    salida: list[dict[str, Any]] = []
    for fila in filas:
        inicio = _a_utc(
            fila.get("InicioUTC") or fila.get("FechaInicioUTC") or fila.get("FechaUTC")
        )
        fin = _a_utc(fila.get("FinUTC"))
        referencia = inicio or fin
        if referencia is None or not (utc_desde <= referencia < utc_hasta):
            continue
        salida.append(
            {
                "idEjecucion": int(fila["IdEjecucion"]),
                "codigo": str(fila["Codigo"]),
                "modulo": str(fila.get("Modulo") or ""),
                "resultado": fila.get("Resultado"),
                "inicioUtc": inicio,
                "finUtc": fin,
                "procesados": int(fila.get("Procesados") or 0),
                "modificados": int(fila.get("Modificados") or 0),
                "codigoError": fila.get("CodigoError"),
                "ejecutadaPor": fila.get("EjecutadaPor"),
                "motivo": fila.get("Motivo"),
            }
        )
    return salida


REPORTE_SIS_01 = registrar(
    Definicion(
        codigo="SIS-01",
        base="seguridad",
        sql="",
        fuente=fuente_tareas,
        columnas=(
            Columna("idEjecucion", "Ejecución", "numero"),
            Columna("codigo", "Código", "texto"),
            Columna("modulo", "Módulo", "texto"),
            Columna("resultado", "Resultado", "texto"),
            Columna("inicioUtc", "Inicio UTC", "fecha"),
            Columna("finUtc", "Fin UTC", "fecha"),
            Columna("procesados", "Procesados", "numero", total=True),
            Columna("modificados", "Modificados", "numero", total=True),
            Columna("codigoError", "Código error", "texto"),
            Columna("ejecutadaPor", "Ejecutada por", "texto"),
            Columna("motivo", "Motivo", "texto"),
        ),
        filtros=(
            Filtro("desde", "Desde", "fecha", obligatorio=True),
            Filtro("hasta", "Hasta", "fecha", obligatorio=True),
            Filtro("codigo", "Tarea", "texto"),
            Filtro(
                "resultado",
                "Resultado",
                "opcion",
                opciones=("Exitoso", "Parcial", "Fallido"),
            ),
        ),
        orden=("idEjecucion",),
        filtro_desde="desde",
        filtro_hasta="hasta",
    )
)
