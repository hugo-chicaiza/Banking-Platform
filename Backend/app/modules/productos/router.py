"""Catalogo de productos con roles y permisos de la sesion WorkOS.

Consultar exige prd-consultar, escribir prd-editar y la ficha imprimible además
prd-exportar (permisos generales de WorkOS, ver core/security/permisos.py).
Solo se elimina un Borrador sin uso.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy import Connection, text

from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    solo_parametros,
)
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.api.trazas import trazar
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, UsuarioActual, require_auth, require_permiso
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.motores import motor
from app.modules.aprobaciones.registro import Objetivo
from app.modules.parametros.service import hoy
from app.modules.productos import (
    activacion,
    campos_adicionales_api,
    estado_aprobacion,
    numeracion_api,
    programacion_api,
    regla_calendario_api,
    requisitos_api,
    service,
    vinculos,
)
from app.modules.productos.programacion_schemas import CuposNuevos, RestriccionNueva
from app.modules.productos.schemas import (
    CupoCanalVista,
    FichaSubProducto,
    GrupoProducto,
    Producto,
    ProductoCreate,
    ProductoUpdate,
    SegmentoCreditoInfo,
    SubProducto,
    SubProductoCreate,
    SubProductoUpdate,
    TipoProductoInfo,
    VinculosEntrada,
    VinculosVista,
)

_CONSULTA = {"x-permissions": ["prd-consultar"]}
_ESCRITURA = ["ADMIN"]


def _validar_consulta(request: Request) -> None:
    if request.scope["endpoint"] is listar_tipos:
        solo_parametros("idGrupoProducto")(request)
    else:
        solo_parametros()(request)


router = APIRouter(
    prefix="/productos",
    tags=["productos"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_auth),
        Depends(_validar_consulta),
        trazar("PRD", "ProductosFinancieros.Producto"),
    ],
)
Db = Annotated[Connection, Depends(cooperativa)]
IdPath = Annotated[int, Path(ge=1, le=2_147_483_647)]


Lector = Annotated[Usuario, Depends(require_permiso("prd-consultar"))]
Administrador = Annotated[Usuario, Depends(require_permiso("prd-editar"))]
GestorEstado = Annotated[Usuario, Depends(require_permiso("prd-estado"))]


def _solicitar_estado(
    tipo: str,
    id_: int,
    datos: estado_aprobacion.CambioEstado,
    request: Request,
    usuario: Usuario,
    actor: aprobaciones.Actual,
    cola: aprobaciones.Cola,
) -> SolicitudAceptada:
    solicitud = cola.solicitar(
        actor,
        estado_aprobacion.CODIGO,
        Objetivo(tipo, str(id_), None),
        datos.model_dump(mode="json"),
        hoy(),
        aprobaciones.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=solicitud)


@router.post("/{id_producto}/estado", status_code=202, operation_id="PRDProductoEstado")
def solicitar_estado_producto(
    id_producto: IdPath,
    datos: estado_aprobacion.CambioEstado,
    request: Request,
    usuario: GestorEstado,
    actor: aprobaciones.Actual,
    cola: aprobaciones.Cola,
) -> SolicitudAceptada:
    return _solicitar_estado(
        "Producto", id_producto, datos, request, usuario, actor, cola
    )


@router.post(
    "/subproductos/{id_sub_producto}/estado",
    status_code=202,
    operation_id="PRDSubproductoEstado",
)
def solicitar_estado_subproducto(
    id_sub_producto: IdPath,
    datos: estado_aprobacion.CambioEstado,
    request: Request,
    usuario: GestorEstado,
    actor: aprobaciones.Actual,
    cola: aprobaciones.Cola,
) -> SolicitudAceptada:
    return _solicitar_estado(
        "SubProducto", id_sub_producto, datos, request, usuario, actor, cola
    )


class EntradaHistorialEstado(CamelModel):
    id_solicitud: int
    antes: str
    despues: str
    fecha_inicio: datetime
    solicitante: str
    aprobador: str


def _historial_estado(
    tipo: str, id_: int, usuario: Usuario
) -> list[EntradaHistorialEstado]:
    with motor("seguridad").connect() as conn:
        return [
            EntradaHistorialEstado.model_validate(dict(fila))
            for fila in conn.execute(
                text("""
                    SELECT s.IdSolicitud AS idSolicitud, JSON_VALUE(s.Antes, '$.estado') AS antes,
                        JSON_VALUE(s.Despues, '$.estado') AS despues,
                        CONVERT(varchar(33), e.FechaEvento, 126) + 'Z' AS fechaInicio,
                        s.NombreSolicitante AS solicitante, s.NombreResolutor AS aprobador
                    FROM Seguridad.SolicitudAprobacion s
                    JOIN Seguridad.SolicitudAprobacionEvento e
                      ON e.IdSolicitud = s.IdSolicitud AND e.EstadoNuevo = 'Ejecutada'
                    WHERE s.IdOrganizacion = :org AND s.CodigoTransaccion = 'PRD-ESTADO'
                      AND s.TipoObjetivo = :tipo AND s.IdObjetivo = :id AND s.Estado = 'Ejecutada'
                    ORDER BY e.FechaEvento DESC, s.IdSolicitud DESC
                """),
                {"org": usuario.id_organizacion, "tipo": tipo, "id": str(id_)},
            ).mappings()
        ]


@router.get("/{id_producto}/historial", operation_id="PRDProductoHistorialEstado")
def historial_estado_producto(
    id_producto: IdPath, usuario: Lector
) -> list[EntradaHistorialEstado]:
    return _historial_estado("Producto", id_producto, usuario)


@router.get(
    "/subproductos/{id_sub_producto}/historial",
    operation_id="PRDSubproductoHistorialEstado",
)
def historial_estado_subproducto(
    id_sub_producto: IdPath, usuario: Lector
) -> list[EntradaHistorialEstado]:
    return _historial_estado("SubProducto", id_sub_producto, usuario)


def _exportador(
    usuario: Lector,
    _: Annotated[Usuario, Depends(require_permiso("prd-exportar"))],
) -> Usuario:
    return usuario


Exportador = Annotated[Usuario, Depends(_exportador)]


@router.get(
    "",
    operation_id="PRDListar",
    response_model=list[Producto],
    openapi_extra=_CONSULTA,
)
def listar_productos(_: Lector, conn: Db) -> list[Producto]:
    """Todos los productos (activos e inactivos) con todos sus subproductos."""
    return service.listar_productos(conn)


# Antes de /{id_producto}: si no, «grupos» y «tipos» se tomarían como id de producto
@router.get(
    "/grupos",
    operation_id="PRDGrupos",
    response_model=list[GrupoProducto],
    openapi_extra=_CONSULTA,
)
def listar_grupos(_: Lector, conn: Db) -> list[GrupoProducto]:
    """Productos de primer nivel activos (Cuentas, Tarjetas, Créditos, Inversiones…): una
    pestaña cada uno. Se crean y editan en el catálogo «grupos-producto»."""
    return service.listar_grupos(conn)


@router.get(
    "/segmentos-credito",
    operation_id="PRDSegmentosCredito",
    response_model=list[SegmentoCreditoInfo],
    openapi_extra=_CONSULTA,
)
def listar_segmentos(_: Lector, conn: Db) -> list[SegmentoCreditoInfo]:
    """Segmentos de crédito SEPS activos para el formulario del producto de crédito. Se
    administran en el catálogo «segmentos-credito»."""
    return service.listar_segmentos(conn)


@router.get(
    "/tipos",
    operation_id="PRDTipos",
    response_model=list[TipoProductoInfo],
    openapi_extra=_CONSULTA,
)
def listar_tipos(
    _: Lector,
    conn: Db,
    id_grupo: Annotated[
        int | None, Query(alias="idGrupoProducto", ge=1, le=2147483647)
    ] = None,
) -> list[TipoProductoInfo]:
    """Tipos de producto que trae el software (no se crean desde la API)."""
    return service.listar_tipos(conn, id_grupo)


@router.get(
    "/subproductos/{id_sub_producto}/ficha/imprimible",
    operation_id="PRDSubFichaImprimible",
    response_model=FichaSubProducto,
    openapi_extra={
        "x-permissions": ["prd-consultar", "prd-exportar"],
    },
)
def ficha_imprimible(
    id_sub_producto: IdPath, _: Exportador, conn: Db
) -> FichaSubProducto:
    return service.ficha_subproducto(conn, id_sub_producto)


@router.get(
    "/subproductos/{id_sub_producto}/ficha",
    operation_id="PRDSubFicha",
    response_model=FichaSubProducto,
    openapi_extra=_CONSULTA,
)
def ficha_subproducto(id_sub_producto: IdPath, _: Lector, conn: Db) -> FichaSubProducto:
    """Lo que el asesor lee al cliente: elegibilidad, cupos, restricciones, tasas,
    comisiones, seguros y amortización, con lo heredado del producto."""
    return service.ficha_subproducto(conn, id_sub_producto)


@router.get(
    "/{id_producto}",
    operation_id="PRDObtener",
    response_model=Producto,
    openapi_extra=_CONSULTA,
)
def obtener_producto(id_producto: IdPath, _: Lector, conn: Db) -> Producto:
    return service.obtener_producto(conn, id_producto)


@router.post(
    "",
    operation_id="PRDCrear",
    response_model=Producto,
    status_code=201,
    openapi_extra={"x-roles": _ESCRITURA},
)
def crear_producto(
    payload: ProductoCreate, request: Request, usuario: Administrador, conn: Db
) -> Producto:
    """Crea un producto inactivo. Para certificados indique el idTipoProducto de CERTIFICADO_APORTACION."""
    return service.crear_producto(conn, payload, usuario, ip_cliente(request.scope))


# Antes de /{id_producto}: si no, «subproductos» se tomaría como id de producto
@router.get(
    "/subproductos/{id_sub_producto}/vinculos",
    operation_id="PRDSubVinculos",
    response_model=VinculosVista,
    openapi_extra=_CONSULTA,
)
def obtener_vinculos_subproducto(
    id_sub_producto: IdPath, _: Lector, conn: Db
) -> VinculosVista:
    """Tasas, comisiones, seguros y amortización del subproducto, y los del producto."""
    return vinculos.obtener(conn, "subproducto", id_sub_producto)


@router.put(
    "/subproductos/{id_sub_producto}/vinculos",
    operation_id="PRDSubVinculosGuardar",
    response_model=VinculosVista,
    openapi_extra={"x-roles": _ESCRITURA},
)
def guardar_vinculos_subproducto(
    id_sub_producto: IdPath,
    payload: VinculosEntrada,
    request: Request,
    usuario: Administrador,
    conn: Db,
) -> VinculosVista:
    return vinculos.guardar(
        conn,
        "subproducto",
        id_sub_producto,
        payload,
        usuario,
        ip_cliente(request.scope),
    )


@router.get(
    "/subproductos/{id_sub_producto}/cupos",
    operation_id="PRDSubCupos",
    response_model=list[CupoCanalVista],
    openapi_extra=_CONSULTA,
)
def listar_cupos(id_sub_producto: IdPath, _: Lector, conn: Db) -> list[CupoCanalVista]:
    """Cuentas y tarjetas: máximos por canal (diario, mensual, por transacción, número)."""
    return service.listar_cupos(conn, id_sub_producto)


@router.put(
    "/subproductos/{id_sub_producto}/cupos",
    operation_id="PRDSubCuposGuardar",
    status_code=202,
    response_model=SolicitudAceptada,
    openapi_extra={"x-permissions": ["prd-condicion"]},
)
def guardar_cupos(
    id_sub_producto: IdPath,
    payload: CuposNuevos,
    request: Request,
    usuario: programacion_api.Proponente,
    actor: aprobaciones.Actual,
    cola: aprobaciones.Cola,
) -> SolicitudAceptada:
    return programacion_api.cupos(
        id_sub_producto, payload, request, usuario, actor, cola
    )


@router.get(
    "/subproductos/{id_sub_producto}/restricciones",
    operation_id="PRDSubRestricciones",
    openapi_extra=_CONSULTA,
)
def obtener_restricciones(
    id_sub_producto: IdPath, _: Lector, conn: Db, usuario: UsuarioActual
) -> dict:
    """Conserva campos E3-02 y agrega los conjuntos completos E3-03."""
    anteriores = service.obtener_restricciones(conn, id_sub_producto)
    historia = programacion_api.leer(id_sub_producto, conn, usuario)
    return {
        **anteriores.model_dump(mode="json", by_alias=True),
        "conjuntos": historia["restricciones"],
        "tiposRestriccion": historia["tiposRestriccion"],
    }


@router.put(
    "/subproductos/{id_sub_producto}/restricciones",
    operation_id="PRDSubRestriccionesGuardar",
    status_code=202,
    response_model=SolicitudAceptada,
    openapi_extra={"x-permissions": ["prd-condicion"]},
)
def guardar_restricciones(
    id_sub_producto: IdPath,
    payload: RestriccionNueva,
    request: Request,
    usuario: programacion_api.Proponente,
    actor: aprobaciones.Actual,
    cola: aprobaciones.Cola,
) -> SolicitudAceptada:
    return programacion_api.solicitar(
        id_sub_producto,
        programacion_api.Cambio(
            clase="restricciones",
            accion="programar",
            datos=payload.model_dump(mode="json", by_alias=True),
        ),
        request,
        usuario,
        actor,
        cola,
    )


@router.patch(
    "/subproductos/{id_sub_producto}",
    operation_id="PRDSubEditar",
    response_model=SubProducto,
    openapi_extra={"x-roles": _ESCRITURA},
)
def actualizar_subproducto(
    id_sub_producto: IdPath,
    payload: SubProductoUpdate,
    request: Request,
    usuario: Administrador,
    conn: Db,
) -> SubProducto:
    return service.actualizar_subproducto(
        conn, id_sub_producto, payload, usuario, ip_cliente(request.scope)
    )


@router.patch(
    "/{id_producto}",
    operation_id="PRDEditar",
    response_model=Producto,
    openapi_extra={"x-roles": _ESCRITURA},
)
def actualizar_producto(
    id_producto: IdPath,
    payload: ProductoUpdate,
    request: Request,
    usuario: Administrador,
    conn: Db,
) -> Producto:
    return service.actualizar_producto(
        conn, id_producto, payload, usuario, ip_cliente(request.scope)
    )


@router.post(
    "/{id_producto}/subproductos",
    operation_id="PRDSubCrear",
    response_model=SubProducto,
    status_code=201,
    openapi_extra={"x-roles": _ESCRITURA},
)
def crear_subproducto(
    id_producto: IdPath,
    payload: SubProductoCreate,
    request: Request,
    usuario: Administrador,
    conn: Db,
) -> SubProducto:
    return service.crear_subproducto(
        conn, id_producto, payload, usuario, ip_cliente(request.scope)
    )


@router.get(
    "/{id_producto}/vinculos",
    operation_id="PRDVinculos",
    response_model=VinculosVista,
    openapi_extra=_CONSULTA,
)
def obtener_vinculos_producto(
    id_producto: IdPath, _: Lector, conn: Db
) -> VinculosVista:
    """Lo vinculado al producto aplica a todos sus subproductos."""
    return vinculos.obtener(conn, "producto", id_producto)


@router.put(
    "/{id_producto}/vinculos",
    operation_id="PRDVinculosGuardar",
    response_model=VinculosVista,
    openapi_extra={"x-roles": _ESCRITURA},
)
def guardar_vinculos_producto(
    id_producto: IdPath,
    payload: VinculosEntrada,
    request: Request,
    usuario: Administrador,
    conn: Db,
) -> VinculosVista:
    return vinculos.guardar(
        conn, "producto", id_producto, payload, usuario, ip_cliente(request.scope)
    )


@router.delete(
    "/{id_producto}",
    operation_id="PRDEliminar",
    status_code=204,
    openapi_extra={"x-roles": _ESCRITURA},
)
def eliminar_producto(
    id_producto: IdPath, request: Request, usuario: Administrador, conn: Db
) -> Response:
    """Solo un producto inactivo que nunca se usó; con uso, 409 PRODUCTO_EN_USO."""
    service.eliminar_producto(conn, id_producto, usuario, ip_cliente(request.scope))
    return Response(status_code=204)


router.include_router(programacion_api.router)
router.include_router(numeracion_api.router)
router.include_router(regla_calendario_api.router)
router.include_router(requisitos_api.router)
router.include_router(activacion.router)
router.include_router(campos_adicionales_api.router)
