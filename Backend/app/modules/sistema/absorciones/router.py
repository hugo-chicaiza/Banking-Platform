"""PAR-I09.2 · Rutas de la absorción: registrar, mapear, cargar y simular."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy import Connection
from starlette.concurrency import run_in_threadpool

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.trazas import trazar
from app.core.database.db import cooperativa
from app.core.security.auth import (
    Usuario,
    UsuarioAuditoria,
    require_auth,
    require_roles,
)
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.servicio import Servicio
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.sistema.absorciones import confirmacion, service
from app.modules.sistema.absorciones.schemas import (
    Absorcion,
    AbsorcionEntrada,
    Anexo,
    AnexoCargado,
    CorteSolicitado,
    Equivalencia,
    Equivalencias,
    Preparacion,
    Simulacion,
)
from app.modules.sistema.lotes import formatos

router = APIRouter(
    prefix="/sistema/absorciones",
    tags=["absorciones"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_auth), trazar("ABS", "Sistema.Absorcion")],
)

_ROLES = {"x-roles": ["ADMIN", "CONTADOR"]}
Db = Annotated[Connection, Depends(cooperativa)]
Operador = Annotated[Usuario, Depends(require_roles("ADMIN", "CONTADOR"))]
IdAbsorcion = Annotated[int, Path(ge=1, le=2147483647)]


@router.get("", operation_id="ABSListar", openapi_extra=_ROLES)
def listar(conn: Db, _usuario: Operador) -> list[Absorcion]:
    return service.listar(conn)


@router.post("", operation_id="ABSCrear", status_code=201, openapi_extra=_ROLES)
def crear(
    entrada: AbsorcionEntrada,
    conn: Db,
    _usuario: Operador,
    actor: UsuarioAuditoria,
) -> Absorcion:
    return service.crear(conn, entrada, actor)


@router.get(
    "/{idAbsorcion}/equivalencias",
    operation_id="ABSEquivalencias",
    openapi_extra=_ROLES,
)
def listar_equivalencias(
    idAbsorcion: IdAbsorcion, conn: Db, _usuario: Operador
) -> list[Equivalencia]:
    return service.listar_equivalencias(conn, idAbsorcion)


@router.put(
    "/{idAbsorcion}/equivalencias",
    operation_id="ABSGuardarEquivalencias",
    openapi_extra=_ROLES,
)
def guardar_equivalencias(
    idAbsorcion: IdAbsorcion,
    cuerpo: Equivalencias,
    conn: Db,
    _usuario: Operador,
) -> list[Equivalencia]:
    return service.guardar_equivalencias(conn, idAbsorcion, cuerpo.equivalencias)


@router.put(
    "/{idAbsorcion}/anexos/{anexo}",
    operation_id="ABSCargarAnexo",
    openapi_extra={
        **_ROLES,
        "requestBody": {
            "required": True,
            "content": {"application/octet-stream": {"schema": {"type": "string"}}},
        },
    },
)
async def cargar_anexo(
    request: Request,
    idAbsorcion: IdAbsorcion,
    anexo: Anexo,
    conn: Db,
    _usuario: Operador,
    actor: UsuarioAuditoria,
    formato: Annotated[Literal["EXCEL", "XML", "JSON"], Query()],
    archivo: Annotated[str, Query(min_length=1, max_length=200)],
) -> AnexoCargado:
    """El cuerpo es el archivo."""
    contenido = bytearray()
    async for fragmento in request.stream():
        if len(contenido) + len(fragmento) > formatos.MAX_BYTES:
            raise problema(413, "ARCHIVO_MUY_GRANDE", "El archivo supera 2 MB.")
        contenido.extend(fragmento)
    return await run_in_threadpool(
        service.cargar_anexo,
        conn,
        idAbsorcion,
        anexo,
        formato,
        archivo,
        bytes(contenido),
        actor,
    )


@router.get(
    "/{idAbsorcion}/simulacion", operation_id="ABSSimular", openapi_extra=_ROLES
)
def simular(idAbsorcion: IdAbsorcion, conn: Db, _usuario: Operador) -> Simulacion:
    return service.calcular(conn, idAbsorcion)


@router.post(
    "/{idAbsorcion}/preparacion",
    operation_id="ABSPreparar",
    openapi_extra={"x-roles": ["ADMIN"]},
)
def preparar(
    idAbsorcion: IdAbsorcion,
    request: Request,
    conn: Db,
    usuario: Annotated[Usuario, Depends(require_roles("ADMIN"))],
    actor: UsuarioAuditoria,
    limite: Annotated[int, Query(ge=1, le=500)] = 200,
) -> Preparacion:
    """Fase 1: repetir hasta que `pendientes` sea 0.

    Solo ADMIN: registra evaluaciones de riesgo, que CONTADOR no puede hacer."""
    agencia = usuario.agencia()
    if agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    ip = ip_cliente(request.scope)
    return confirmacion.preparar(conn, idAbsorcion, limite, agencia, actor, ip)


@router.post(
    "/{idAbsorcion}/corte",
    operation_id="ABSSolicitarCorte",
    status_code=202,
    openapi_extra=_ROLES,
)
def solicitar_corte(
    idAbsorcion: IdAbsorcion,
    conn: Db,
    usuario: Operador,
    request: Request,
) -> CorteSolicitado:
    """Fase 2: otra persona lo aprueba en /aprobaciones."""
    agencia = usuario.agencia()
    if agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    objetivo = confirmacion.Objetivo(
        confirmacion.TIPO_OBJETIVO, str(idAbsorcion), agencia
    )
    actor = aprobaciones.actual(usuario)
    Servicio.puede_solicitar(actor, confirmacion.OPERACION, objetivo)
    conn.rollback()
    return CorteSolicitado(
        id_solicitud=aprobaciones.servicio().solicitar(
            actor,
            confirmacion.CODIGO,
            objetivo,
            {"idAbsorcion": idAbsorcion},
            ahora_ecuador().date(),
            aprobaciones.contexto(request, usuario),
        )
    )
