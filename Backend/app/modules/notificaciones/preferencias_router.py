"""Preferencias de avisos y altas o bajas de envíos de un cliente (NOT-I02)."""

from datetime import UTC
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute
from app.core.api.middleware import ip_cliente
from app.core.api.trazas import trazar
from app.core.database.db import cooperativa
from app.core.security import audit
from app.core.security.auth import Usuario, require_auth, require_roles
from app.core.security.operador import IdInterno, auditar, exigir_id_interno
from app.modules.notificaciones import preferencias as service
from app.modules.notificaciones import ritmo
from app.modules.notificaciones.plantillas_schemas import (
    Preferencias,
    PreferenciasEdicion,
    SimulacionAviso,
    SimulacionEntrada,
    SuscripcionNueva,
)

_ROLES = ("ASESOR", "SUPERVISOR", "ADMIN")


def _sin_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


# En cualquier agencia: una baja se recibe donde el cliente la pida
router = APIRouter(
    prefix="/notificaciones/clientes/{idCliente}",
    tags=["notificaciones"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_auth),
        trazar("NOT", "Notificaciones.PreferenciaAviso"),
        Depends(_sin_cache),
    ],
)

Coop = Annotated[Connection, Depends(cooperativa)]
Actual = Annotated[Usuario, Depends(require_auth)]
IdCliente = Annotated[int, Path(alias="idCliente", ge=1, le=2_147_483_647)]
_ACCESO: dict[str, Any] = {
    "dependencies": [Depends(require_roles(*_ROLES))],
    "openapi_extra": {"x-roles": list(_ROLES)},
}
_ACCION: dict[str, Any] = _ACCESO | {
    "dependencies": [*_ACCESO["dependencies"], Depends(ritmo.acciones)]
}


def _obtener(conn: Connection, id_cliente: int) -> dict[str, Any]:
    datos = service.obtener(conn, id_cliente)
    for registro in datos["historial"]:
        registro["registrado_utc"] = registro["registrado_utc"].replace(tzinfo=UTC)
    return datos


@router.get(
    "/preferencias",
    operation_id="NOTPreferenciasObtener",
    response_model=Preferencias,
    dependencies=[*_ACCESO["dependencies"], Depends(ritmo.consultas)],
    openapi_extra=_ACCESO["openapi_extra"],
)
def obtener_preferencias(
    id_cliente: IdCliente, request: Request, usuario: Actual, conn: Coop
) -> dict[str, Any]:
    datos = _obtener(conn, id_cliente)
    audit.registrar(
        audit.EventoAuditoria(
            accion="NOT_PREFERENCIAS_CONSULTADAS",
            tabla="Notificaciones.PreferenciaAviso",
            id_registro=str(id_cliente),
            resultado="Exitoso",
            usuario=usuario.interno(),
            ip=ip_cliente(request.scope),
            descripcion="consulta de las preferencias de avisos de un cliente",
            roles=usuario.roles_texto(),
            agencia=usuario.agencia(),
            sesion=usuario.id_sesion,
        )
    )
    return datos


@router.put(
    "/preferencias",
    operation_id="NOTPreferenciasGuardar",
    response_model=Preferencias,
    **_ACCION,
)
def guardar_preferencias(
    id_cliente: IdCliente,
    datos: PreferenciasEdicion,
    request: Request,
    usuario: Actual,
    conn: Coop,
    id_interno: IdInterno,
) -> dict[str, Any]:
    """Canales, horario y monto mínimo, solo para avisos informativos y comerciales."""
    autor = exigir_id_interno(id_interno)
    with (
        auditar(
            "NOT_PREFERENCIAS_EDITADAS",
            "Notificaciones.PreferenciaAviso",
            usuario,
            ip_cliente(request.scope),
            "preferencias de avisos",
            str(id_cliente),
        ) as registro,
        conn.begin(),
    ):
        cambios = service.guardar(
            conn,
            id_cliente,
            canales=datos.canales,
            hora_desde=datos.hora_desde,
            hora_hasta=datos.hora_hasta,
            monto_minimo=datos.monto_minimo,
            por=autor,
            version=datos.version,
        )
        registro.confirmar(conn, cambios=cambios)
    return _obtener(conn, id_cliente)


@router.post(
    "/suscripciones",
    operation_id="NOTSuscripcionRegistrar",
    response_model=Preferencias,
    status_code=201,
    **_ACCESO,
)
def registrar_suscripcion(
    id_cliente: IdCliente,
    datos: SuscripcionNueva,
    request: Request,
    usuario: Actual,
    conn: Coop,
    id_interno: IdInterno,
) -> dict[str, Any]:
    """Alta, confirmación, baja u oposición. Rige desde que se guarda."""
    if datos.accion in ("ALTA", "CONFIRMACION"):
        # Una baja o una oposición nunca se frena
        ritmo.contar(usuario, "acciones")
    autor = exigir_id_interno(id_interno)
    with (
        auditar(
            "NOT_SUSCRIPCION_REGISTRADA",
            "Notificaciones.Suscripcion",
            usuario,
            ip_cliente(request.scope),
            f"tipo={datos.tipo} accion={datos.accion} medio={datos.medio}",
            str(id_cliente),
        ) as registro,
        conn.begin(),
    ):
        service.suscribir(
            conn,
            id_cliente,
            tipo=datos.tipo,
            accion=datos.accion,
            medio=datos.medio,
            referencia=datos.referencia,
            version_texto=datos.version_texto,
            otorgante=datos.otorgante,
            por=autor,
        )
        registro.confirmar(conn)
    return _obtener(conn, id_cliente)


@router.post(
    "/preferencias/simulacion",
    operation_id="NOTPreferenciasSimular",
    response_model=SimulacionAviso,
    **_ACCION,
)
def simular(
    id_cliente: IdCliente, datos: SimulacionEntrada, conn: Coop
) -> dict[str, Any]:
    """Dice si un aviso así saldría ahora. No guarda ni envía nada."""
    resultado = service.simular(conn, id_cliente, datos.evento, datos.monto)
    if resultado["proximo_utc"] is not None:
        resultado["proximo_utc"] = resultado["proximo_utc"].replace(tzinfo=UTC)
    return resultado
