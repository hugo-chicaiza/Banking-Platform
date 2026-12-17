"""Reporte APR-01: historial y antigüedad de aprobaciones (E8-07)."""

from datetime import date
from typing import Any

from sqlalchemy import Connection

from app.core.database.db import get_engine
from app.core.security.auth import Usuario
from app.integrations.workos_client import get_organizacion_id
from app.modules.aprobaciones import lecturas
from app.modules.reportes.definicion import Columna, Definicion, Filtro, registrar


def _dias_alerta() -> int:
    with get_engine("cooperativa").connect() as coop:
        return lecturas.dias_alerta(coop)


def _organizacion(usuario: Usuario) -> str:
    return usuario.id_organizacion or get_organizacion_id()


def fuente_aprobaciones(
    conn: Connection, filtros: dict[str, Any], usuario: Usuario
) -> list[dict[str, Any]]:
    """APR-01: reutiliza la consulta y alcance de historial de aprobaciones."""
    desde: date = filtros["desde"]
    hasta: date = filtros["hasta"]
    global_admin = "ADMIN" in usuario.roles and not bool(
        {"CAJERO", "ASESOR"} & set(usuario.roles)
    )
    items = lecturas.consultar_historial_reporte(
        conn,
        org=_organizacion(usuario),
        global_admin=global_admin,
        agencias=usuario.agencias_permitidas(),
        desde=desde,
        hasta=hasta,
        dias_alerta=_dias_alerta(),
        agencia=filtros.get("agencia"),
        estado=filtros.get("estado"),
        operacion=filtros.get("operacion"),
        ver_corte=lecturas.puede_ver_corte(usuario),
    )
    return [
        {
            "idSolicitud": item.id_solicitud,
            "operacion": item.codigo_transaccion,
            "estado": item.estado.value,
            "agencia": item.id_agencia,
            "solicitante": item.solicitante.nombre or item.solicitante.sujeto,
            "aprobador": (
                (item.aprobador.nombre or item.aprobador.sujeto)
                if item.aprobador
                else None
            ),
            "fechaSolicitud": item.fecha_solicitud,
            "fechaResolucion": item.fecha_resolucion,
            "antiguedadDias": item.antiguedad_dias,
            "vencida": "Sí" if item.vencida else "No",
            "resultadoEjecucion": item.resultado_ejecucion,
        }
        for item in items
    ]


REPORTE_APR_01 = registrar(
    Definicion(
        codigo="APR-01",
        base="seguridad",
        sql="",
        fuente=fuente_aprobaciones,
        columnas=(
            Columna("idSolicitud", "Solicitud", "numero"),
            Columna("operacion", "Operación", "texto"),
            Columna("estado", "Estado", "texto"),
            Columna("agencia", "Agencia", "texto"),
            Columna("solicitante", "Solicitante", "texto"),
            Columna("aprobador", "Aprobador", "texto"),
            Columna("fechaSolicitud", "Fecha solicitud", "fecha"),
            Columna("fechaResolucion", "Fecha resolución", "fecha"),
            Columna("antiguedadDias", "Antigüedad (días)", "numero"),
            Columna("vencida", "Vencida", "texto"),
            Columna("resultadoEjecucion", "Resultado ejecución", "texto"),
        ),
        filtros=(
            Filtro("desde", "Desde", "fecha", obligatorio=True),
            Filtro("hasta", "Hasta", "fecha", obligatorio=True),
            Filtro(
                "estado",
                "Estado",
                "opcion",
                opciones=(
                    "Pendiente",
                    "Aprobada",
                    "Ejecutada",
                    "Rechazada",
                    "Cancelada",
                    "Fallida",
                ),
            ),
            Filtro("operacion", "Operación", "texto"),
            Filtro("agencia", "Agencia", "texto"),
        ),
        orden=("fechaSolicitud", "idSolicitud"),
        filtro_desde="desde",
        filtro_hasta="hasta",
    )
)
