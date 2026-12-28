"""E2-04 (#373) · Tipos de asiento y conceptos contables: contrato.

Roles: consultan CONTADOR, AUDITOR, ADMIN y SUPERVISOR; editan los de
con-plantilla-editar (CONTADOR, ADMIN y SUPERVISOR). Se incluye en el router de
contabilidad, así que también exige la agencia matriz (exigir_matriz).

Los tipos de asiento no tienen alta ni baja: los entrega el software (criterio 2). Son
comunes a todas las cooperativas, así que editarlos exige además ser administrador de
plataforma. Los conceptos no tienen DELETE: se desactivan (criterio 3). Las reglas y la
auditoría están en tipos_conceptos.py.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_roles
from app.core.security.permisos import PERMISOS
from app.core.security.plataforma import require_administrador_plataforma
from app.modules.contabilidad import tipos_conceptos
from app.modules.contabilidad.schemas import (
    INT32_MAX,
    ConceptoContable,
    ConceptoContableCrear,
    ConceptoContableEditar,
    TipoAsiento,
    TipoAsientoEditar,
)

ROLES_LECTURA = ["CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR"]
ROLES_EDICION = list(PERMISOS["con-plantilla-editar"])

lectura = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles(*ROLES_LECTURA)), Depends(solo_parametros())],
)
edicion = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles(*ROLES_EDICION)), Depends(solo_parametros())],
)
Db = Annotated[Connection, Depends(cooperativa)]
IdTipoAsiento = Annotated[int, Path(alias="idTipoAsiento", ge=1, le=INT32_MAX)]
IdConceptoContable = Annotated[
    int, Path(alias="idConceptoContable", ge=1, le=INT32_MAX)
]


def _error(status: int, descripcion: str) -> dict[str, Any]:
    return {**RESPUESTAS_ERROR[status], "description": descripcion}


_SIN_CAMBIOS = _error(
    400, "DATOS_INVALIDOS: cuerpo inválido, con campos no editables o sin cambios."
)
_TIPO_NO_EXISTE = _error(404, "TIPO_ASIENTO_NO_ENCONTRADO: el tipo no existe.")
_CONCEPTO_NO_EXISTE = _error(404, "CONCEPTO_NO_ENCONTRADO: el concepto no existe.")


@lectura.get(
    "/tipos-asiento",
    operation_id="E204TiposAsiento",
    response_model=list[TipoAsiento],
    openapi_extra={"x-roles": ROLES_LECTURA},
)
def listar_tipos_asiento(conn: Db) -> Any:
    """Todos los tipos de asiento, activos e inactivos. Es la lista completa: los tipos
    los entrega el software y no se crean desde la API."""
    return tipos_conceptos.listar_tipos(conn)


@edicion.patch(
    "/tipos-asiento/{idTipoAsiento}",
    operation_id="E204EditarTipoAsiento",
    dependencies=[Depends(require_administrador_plataforma)],
    response_model=TipoAsiento,
    responses={
        400: _SIN_CAMBIOS,
        404: _TIPO_NO_EXISTE,
        409: _error(
            409,
            "TIPO_ASIENTO_CON_PLANTILLA_VIGENTE: un tipo automático con plantilla "
            "vigente no se desactiva. TIPO_ASIENTO_PROTEGIDO: el sistema usa el tipo "
            "(ASIENTO_MANUAL, MANUAL_APERTURA, MANUAL_RECLASIFICACION) y no se "
            "desactiva.",
        ),
        422: _error(
            422,
            "APROBACION_SOLO_MANUAL: requiereAprobacion solo se acepta en tipos "
            "manuales.",
        ),
    },
    openapi_extra={"x-roles": ROLES_EDICION},
)
def editar_tipo_asiento(
    conn: Db,
    id_tipo: IdTipoAsiento,
    datos: TipoAsientoEditar,
    usuario: UsuarioActual,
    request: Request,
) -> Any:
    """Activa o desactiva un tipo, cambia su nombre o descripción y, si es manual,
    guarda si requiere aprobación. 200 con el tipo; si no cambia nada, 200 sin escribir.
    Los tipos son comunes a todas las cooperativas: solo el administrador de plataforma.
    Auditoría: CON_TIPO_ASIENTO_EDITADO."""
    return tipos_conceptos.editar_tipo(
        conn, id_tipo, datos, usuario, ip_cliente(request.scope)
    )


@lectura.get(
    "/conceptos",
    operation_id="E204Conceptos",
    response_model=list[ConceptoContable],
    openapi_extra={"x-roles": ROLES_LECTURA},
)
def listar_conceptos(conn: Db) -> Any:
    """Todos los conceptos contables, activos e inactivos."""
    return tipos_conceptos.listar_conceptos(conn)


@edicion.post(
    "/conceptos",
    operation_id="E204CrearConcepto",
    status_code=201,
    response_model=ConceptoContable,
    responses={
        409: _error(409, "CONCEPTO_DUPLICADO: ya existe un concepto con ese código."),
    },
    openapi_extra={"x-roles": ROLES_EDICION},
)
def crear_concepto(
    conn: Db, datos: ConceptoContableCrear, usuario: UsuarioActual, request: Request
) -> Any:
    """Alta de un concepto; nace Activo. 201 con el concepto. Auditoría:
    CON_CONCEPTO_CREADO."""
    return tipos_conceptos.crear_concepto(
        conn, datos, usuario, ip_cliente(request.scope)
    )


@edicion.patch(
    "/conceptos/{idConceptoContable}",
    operation_id="E204EditarConcepto",
    response_model=ConceptoContable,
    responses={400: _SIN_CAMBIOS, 404: _CONCEPTO_NO_EXISTE},
    openapi_extra={"x-roles": ROLES_EDICION},
)
def editar_concepto(
    conn: Db,
    id_concepto: IdConceptoContable,
    datos: ConceptoContableEditar,
    usuario: UsuarioActual,
    request: Request,
) -> Any:
    """Cambia el detalle o el estado. Un concepto no se elimina: se desactiva con
    estado Inactivo, tenga o no asientos. 200 con el concepto; si no cambia nada, 200
    sin escribir. Auditoría: CON_CONCEPTO_EDITADO."""
    return tipos_conceptos.editar_concepto(
        conn, id_concepto, datos, usuario, ip_cliente(request.scope)
    )


router = APIRouter()
router.include_router(lectura)
router.include_router(edicion)
