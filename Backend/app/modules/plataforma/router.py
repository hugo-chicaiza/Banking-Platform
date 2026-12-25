"""Plataforma · entidades. Solo el administrador de plataforma (no basta el rol ADMIN).

El `id_entidad` de la ruta dice sobre qué registro se actúa; nunca fija la entidad con
la que se aíslan los datos de la petición, que sigue saliendo de la sesión.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request, Response

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute
from app.core.api.middleware import ip_cliente
from app.core.api.trazas import trazar
from app.core.security.auth import Usuario, require_auth
from app.core.security.plataforma import require_administrador_plataforma
from app.modules.plataforma import service
from app.modules.plataforma.schemas import EntidadAlta, EntidadCambio, EntidadPlataforma


def _sin_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/plataforma/entidades",
    tags=["Plataforma"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_auth),
        Depends(require_administrador_plataforma),
        Depends(_sin_cache),
        trazar("PLA", "Organizacion.Entidad"),
    ],
)


def _actor(
    request: Request, usuario: Annotated[Usuario, Depends(require_auth)]
) -> dict[str, Any]:
    return {
        "usuario": usuario.interno(),
        "ip": ip_cliente(request.scope),
        "roles": usuario.roles_texto(),
        "sesion": usuario.id_sesion,
        "sujeto": usuario.id_usuario,
    }


Actor = Annotated[dict[str, Any], Depends(_actor)]
IdEntidad = Annotated[int, Path(alias="idEntidad", ge=1, le=32767)]


@router.get("", response_model=list[EntidadPlataforma])
def listar() -> list[EntidadPlataforma]:
    return service.listar()


@router.post("", response_model=EntidadPlataforma, status_code=201)
def registrar(datos: EntidadAlta, actor: Actor) -> EntidadPlataforma:
    """Guarda la entidad inactiva y crea su organización; si WorkOS falla, queda
    `organizacionPendiente` y se reintenta con POST /{idEntidad}/organizacion."""
    return service.registrar_entidad(datos, actor)


@router.patch("/{idEntidad}", response_model=EntidadPlataforma)
def editar(
    id_entidad: IdEntidad, datos: EntidadCambio, actor: Actor
) -> EntidadPlataforma:
    return service.editar(id_entidad, datos, actor)


@router.post("/{idEntidad}/organizacion", response_model=EntidadPlataforma)
def crear_organizacion(id_entidad: IdEntidad, actor: Actor) -> EntidadPlataforma:
    return service.crear_organizacion(id_entidad, actor)
