"""Consulta y propuesta de la regla de calendario de un subproducto (PAR-I03, #867)."""

from datetime import UTC, date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Request
from sqlalchemy import Connection, text

from app.core.api.errors import ProblemDetailsRoute
from app.core.api.schemas import CamelModel
from app.core.security.auth import UsuarioActual, require_auth
from app.modules.aprobaciones import router as apr
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.motores import motor
from app.modules.parametros.calendario import (
    REGLA_BASE,
    ConteoMeses,
    Desplazamiento,
)
from app.modules.parametros.service import hoy
from app.modules.productos import programacion
from app.modules.productos import regla_calendario as r
from app.modules.productos.programacion_api import Db, Id, Lector, Proponente

router = APIRouter(
    route_class=ProblemDetailsRoute, dependencies=[Depends(require_auth)]
)

EstadoRegla = Literal["Vigente", "Programada", "Anterior", "Reemplazada"]


class ValoresRegla(CamelModel):
    desplazamiento: Desplazamiento
    base_dias: r.Base
    conteo_meses: ConteoMeses


class ReglaRegistrada(ValoresRegla):
    id_regla: int
    vigencia_desde: date
    revision: int
    estado: EstadoRegla
    responsable: str
    fecha_creacion: datetime


class OpcionesRegla(CamelModel):
    desplazamientos: list[Desplazamiento]
    bases_dias: list[r.Base]
    conteos_meses: list[ConteoMeses]


class ReglaCalendarioVista(CamelModel):
    fecha_consulta: date
    vigente: ValoresRegla
    # None: el tipo de producto no usa reglas de calendario
    opciones: OpcionesRegla | None
    historial: list[ReglaRegistrada]
    solicitud_pendiente: int | None


def _estados(filas: list[dict], fecha: date) -> dict[int, EstadoRegla]:
    """Por fecha cuenta la última revisión; de esas, rige la última iniciada."""
    ultimas = {f["vigencia_desde"]: f["id_regla"] for f in filas}
    iniciadas = [d for d in ultimas if d <= fecha]
    vigente = ultimas[max(iniciadas)] if iniciadas else None
    estados: dict[int, EstadoRegla] = {}
    for f in filas:
        id_ = f["id_regla"]
        if ultimas[f["vigencia_desde"]] != id_:
            estados[id_] = "Reemplazada"
        elif f["vigencia_desde"] > fecha:
            estados[id_] = "Programada"
        else:
            estados[id_] = "Vigente" if id_ == vigente else "Anterior"
    return estados


def _solicitudes(id_sub: int, organizacion: str | None) -> list[dict]:
    with motor("seguridad").connect() as seg:
        return [
            dict(f)
            for f in seg.execute(
                text(
                    """
                    SELECT IdSolicitud, Estado, NombreSolicitante, IdInternoSolicitante
                    FROM Seguridad.SolicitudAprobacion
                    WHERE IdOrganizacion = :org AND CodigoTransaccion = :codigo
                      AND TipoObjetivo = :tipo AND IdObjetivo = :objetivo
                    ORDER BY IdSolicitud DESC
                    """
                ),
                {
                    "org": organizacion,
                    "codigo": r.CODIGO,
                    "tipo": r.TIPO_OBJETIVO,
                    "objetivo": str(id_sub),
                },
            ).mappings()
        ]


@router.get(
    "/subproductos/{id_sub}/regla-calendario", response_model=ReglaCalendarioVista
)
def consultar(
    id_sub: Id, _: Lector, usuario: UsuarioActual, conn: Db
) -> ReglaCalendarioVista:
    return leer(conn, id_sub, usuario.id_organizacion)


def leer(
    conn: Connection, id_sub: int, organizacion: str | None
) -> ReglaCalendarioVista:
    sub = programacion.subproducto(conn, id_sub, permitir_retirado=True)
    filas = r.filas(conn, id_sub)
    conn.rollback()  # Solo lectura: liberar el catálogo antes de consultar la otra base
    solicitudes = _solicitudes(id_sub, organizacion)
    autores = {
        s[
            "IdSolicitud"
        ]: f"{s['NombreSolicitante'] or 'Usuario'}({s['IdInternoSolicitante']})"
        for s in solicitudes
    }
    fecha = hoy()
    estados = _estados(filas, fecha)
    vigente = next((f for f in filas if estados[f["id_regla"]] == "Vigente"), None)
    permitidas = r.opciones(sub["TipoProducto"])
    return ReglaCalendarioVista(
        fecha_consulta=fecha,
        vigente=ValoresRegla.model_validate(
            vigente
            or {
                "desplazamiento": REGLA_BASE.desplazamiento,
                "base_dias": REGLA_BASE.base_dias,
                "conteo_meses": REGLA_BASE.conteo_meses,
            }
        ),
        opciones=OpcionesRegla(
            desplazamientos=list(permitidas.desplazamientos),
            bases_dias=list(permitidas.bases_dias),
            conteos_meses=list(permitidas.conteos_meses),
        )
        if permitidas
        else None,
        historial=[
            ReglaRegistrada.model_validate(
                f
                | {
                    "estado": estados[f["id_regla"]],
                    "responsable": autores.get(f["id_solicitud"], "Registro previo"),
                    "fecha_creacion": f["fecha_creacion"].replace(tzinfo=UTC),
                }
            )
            for f in reversed(filas)
        ],
        solicitud_pendiente=next(
            (
                s["IdSolicitud"]
                for s in solicitudes
                if s["Estado"] in ("Pendiente", "Aprobada")
            ),
            None,
        ),
    )


@router.put(
    "/subproductos/{id_sub}/regla-calendario",
    status_code=202,
    response_model=SolicitudAceptada,
)
def solicitar(
    id_sub: Id,
    datos: r.ReglaCalendarioNueva,
    request: Request,
    _: Proponente,
    usuario: UsuarioActual,
    actor: apr.Actual,
    cola: apr.Cola,
) -> SolicitudAceptada:
    id_solicitud = cola.solicitar(
        actor,
        r.CODIGO,
        r.objetivo_de(id_sub),
        datos.model_dump(mode="json", by_alias=True),
        hoy(),
        apr.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)
