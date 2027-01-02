from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, UsuarioActual, require_auth, require_roles
from app.core.security.operador import IdInterno, auditar, exigir_id_interno
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.auth.agencias import agencia_consulta_asientos, exigir_matriz
from app.modules.contabilidad import (
    apertura,
    filtros_asientos,
    importaciones,
    service,
    trazabilidad,
)
from app.modules.contabilidad.schemas import (
    INT32_MAX,
    Asiento,
    AsientoDetalle,
    AsientoManual,
    AsientoManualCreado,
    CuentaContable,
    CuentaContableCrear,
    CuentaContableEditar,
    CuentaContableEstado,
    EstadoApertura,
    FechaContable,
    MotivoAsientoManual,
    PageAsiento,
)
from app.modules.cuentas.aportes_api import router_contabilidad as aportes_router

from .calendario_anual_api import router as calendario_anual_router
from .cierre_diario_api import router as cierre_diario_router
from .cierre_mensual_api import router as cierre_mensual_router
from .cuentas_producto_api import router as cuentas_producto_router
from .exportacion_libros_api import router as exportacion_libros_router
from .libros_api import router as libros_router
from .plantillas import router as plantillas_router
from .seguro_depositos_api import router as seguro_depositos_router
from .tipos_conceptos_api import router as tipos_conceptos_router

router = APIRouter(
    prefix="/contabilidad",
    tags=["contabilidad"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_auth), Depends(exigir_matriz)],
)

Db = Annotated[Connection, Depends(cooperativa)]

router.include_router(plantillas_router)
router.include_router(cuentas_producto_router)
router.include_router(calendario_anual_router)
router.include_router(cierre_diario_router)
router.include_router(cierre_mensual_router)
router.include_router(aportes_router)
router.include_router(seguro_depositos_router)
router.include_router(libros_router)
# Antes de /asientos/{idAsiento}: si no, «export» se leería como un id
router.include_router(exportacion_libros_router)
router.include_router(tipos_conceptos_router)

# ---------------------------------------------------------------------------
# AC-02 · Fecha contable
# ---------------------------------------------------------------------------
# Roles: AUTH (cualquier usuario autenticado)
# OJO: /fechas-contables/actual debe declararse ANTES que /fechas-contables/{fecha};
# si no, FastAPI tomaría "actual" como si fuera una fecha.


@router.get("/fechas-contables/actual", response_model=FechaContable)
def fecha_contable_actual(conn: Db) -> Any:
    """CON-02 · Fecha contable vigente (según la hora de corte de las 19:00)."""
    return service.obtener_fecha_contable_actual(conn)


@router.get("/fechas-contables/{fecha}", response_model=FechaContable)
def fecha_contable_por_fecha(
    conn: Db,
    fecha: Annotated[str, Path(description="Día calendario, formato YYYY-MM-DD")],
) -> Any:
    """CON-01 · Fila del calendario contable de una fecha (día hábil, feriado, corte)."""
    return service.obtener_fecha_contable(conn, fecha)


# ---------------------------------------------------------------------------
# AC-03 · Plan de cuentas
# ---------------------------------------------------------------------------
# Roles: CONTADOR, AUDITOR, ADMIN
_ROLES_CUENTAS_CONTABLES = ["CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR"]
_cuentas_contables_router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles(*_ROLES_CUENTAS_CONTABLES))],
)


@_cuentas_contables_router.get(
    "/cuentas-contables",
    operation_id="CON03",
    response_model=list[CuentaContable],
    dependencies=[Depends(solo_parametros("q", "imputable"))],
    openapi_extra={"x-roles": _ROLES_CUENTAS_CONTABLES},
)
def listar_cuentas_contables(
    conn: Db,
    q: Annotated[
        str | None,
        Query(min_length=1, max_length=100, description="Código o nombre"),
    ] = None,
    imputable: Annotated[
        bool | None, Query(description="Solo las cuentas imputables")
    ] = None,
) -> Any:
    """CON-03 · Plan de cuentas (CUC), con filtro por texto y por imputable.

    Lista ordenada por código; la jerarquía va en idCuentaSuperior.
    """
    return service.listar_cuentas_contables(conn, q, imputable)


router.include_router(_cuentas_contables_router)


# ---------------------------------------------------------------------------
# #206: alta, edicion, estado y baja funcionales (baja: borrado fisico, CON-03).
# ---------------------------------------------------------------------------
# Roles: CONTADOR, ADMIN y SUPERVISOR crean y editan; el AUDITOR solo lee (CON-03).
_ROLES_ESCRITURA_CUENTAS = ["CONTADOR", "ADMIN", "SUPERVISOR"]
_cuentas_escritura_router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_roles(*_ROLES_ESCRITURA_CUENTAS)),
        Depends(solo_parametros()),
    ],
)
IdCuentaContable = Annotated[int, Path(alias="idCuentaContable", ge=1, le=INT32_MAX)]


def _error(status: int, descripcion: str) -> dict[str, Any]:
    """Respuesta de error de RESPUESTAS_ERROR con la descripción de la ruta."""
    return {**RESPUESTAS_ERROR[status], "description": descripcion}


_PENDIENTE: dict[int | str, dict[str, Any]] = {
    202: {"description": "Pendiente de aprobación. Sin cuerpo."}
}
_NO_HABILITADA = {
    404: {
        "description": "FUNCION_NO_DISPONIBLE: funcion pendiente.",
        "content": RESPUESTAS_ERROR[500]["content"],
    }
}
_NO_EXISTE = {404: _error(404, "CUENTA_NO_ENCONTRADA: la cuenta no existe.")}


@_cuentas_escritura_router.post(
    "/cuentas-contables",
    operation_id="CON03Crear",
    status_code=201,
    response_model=CuentaContable,
    responses={
        **_PENDIENTE,
        404: _error(404, "CUENTA_SUPERIOR_NO_ENCONTRADA: la cuenta padre no existe."),
        409: _error(
            409,
            "CODIGO_DUPLICADO: ya existe una cuenta con ese código. "
            "CUENTA_SUPERIOR_CON_MOVIMIENTOS: el padre es imputable y tiene "
            "movimientos o saldo; si no los tiene, se marca como no imputable.",
        ),
        422: _error(
            422,
            "CODIGO_NO_CORRESPONDE_AL_PADRE: el código no empieza con el del padre.",
        ),
        **_NO_HABILITADA,
    },
    openapi_extra={"x-roles": _ROLES_ESCRITURA_CUENTAS},
)
def crear_cuenta_contable(
    conn: Db, datos: CuentaContableCrear, request: Request, usuario: UsuarioActual
) -> Any:
    """Alta de una cuenta del plan: 201 con la cuenta o 202 si queda pendiente."""
    return service.crear_cuenta_contable(
        conn, usuario, ip_cliente(request.scope), datos
    )


@_cuentas_escritura_router.patch(
    "/cuentas-contables/{idCuentaContable}",
    operation_id="CON03Editar",
    response_model=CuentaContable,
    responses={**_NO_EXISTE, 409: _error(409, "CUENTA_DEL_REGULADOR")},
    openapi_extra={"x-roles": _ROLES_ESCRITURA_CUENTAS},
)
def editar_cuenta_contable(
    conn: Db,
    id_cuenta: IdCuentaContable,
    datos: CuentaContableEditar,
    id_interno: IdInterno,
    usuario: UsuarioActual,
    request: Request,
) -> Any:
    """Renombra un auxiliar contable."""
    actor = exigir_id_interno(id_interno)
    with auditar(
        "CON_CUENTA_EDITADA",
        "Contabilidad.CuentasContables",
        usuario,
        ip_cliente(request.scope),
        "",
        str(id_cuenta),
    ) as registro:
        return service.editar_cuenta_contable(conn, id_cuenta, datos, actor, registro)


@_cuentas_escritura_router.patch(
    "/cuentas-contables/{idCuentaContable}/estado",
    operation_id="CON03Estado",
    response_model=CuentaContable,
    responses={
        **_PENDIENTE,
        **_NO_EXISTE,
        409: _error(409, "CUENTA_CON_SALDO: no se desactiva una cuenta con saldo."),
        **_NO_HABILITADA,
    },
    openapi_extra={"x-roles": _ROLES_ESCRITURA_CUENTAS},
)
def cambiar_estado_cuenta_contable(
    conn: Db,
    id_cuenta: IdCuentaContable,
    datos: CuentaContableEstado,
    request: Request,
    usuario: UsuarioActual,
) -> Any:
    """Activa o desactiva la cuenta: 200 con la cuenta o 202 si queda pendiente."""
    return service.cambiar_estado_cuenta_contable(
        conn, usuario, ip_cliente(request.scope), id_cuenta, datos
    )


@_cuentas_escritura_router.delete(
    "/cuentas-contables/{idCuentaContable}",
    operation_id="CON03Eliminar",
    status_code=204,
    response_class=Response,
    responses={
        **_PENDIENTE,
        **_NO_EXISTE,
        403: _error(
            403,
            "SIN_PERMISO: el rol no escribe cuentas. USUARIO_INTERNO_NO_VINCULADO: "
            "el usuario no tiene vínculo institucional. ACCESO_EXCLUSIVO_MATRIZ: "
            "la agencia activa no es la matriz.",
        ),
        409: _error(
            409,
            "CUENTA_DEL_REGULADOR: es del catálogo del regulador o no es un auxiliar "
            "de 8 o 10 dígitos (igual que la edición). "
            "CUENTA_CON_SUBCUENTAS: tiene cuentas hijas. "
            "CUENTA_CON_SALDO: su saldo no es 0. "
            "CUENTA_EN_USO: tiene movimientos o asientos (también borradores de "
            "asientos manuales y solicitudes de bóveda). "
            "CUENTA_PARAMETRIZADA: la usan plantillas contables o de bóveda, cuentas "
            "por producto, seguros, impuestos, categorías de servicio o la "
            "reclasificación. Para una cuenta con historia está la baja lógica "
            "(PATCH .../estado).",
        ),
    },
    openapi_extra={"x-roles": _ROLES_ESCRITURA_CUENTAS},
)
def eliminar_cuenta_contable(
    conn: Db,
    id_cuenta: IdCuentaContable,
    id_interno: IdInterno,
    usuario: UsuarioActual,
    request: Request,
) -> Response:
    """Borra una cuenta creada por error y nunca usada: 204 sin cuerpo.

    Sin aprobación, igual que el alta. Si la cuenta superior queda sin hijas, sin
    movimientos y sin saldo, vuelve a ser imputable (contrario del alta).
    """
    exigir_id_interno(id_interno)
    service.eliminar_cuenta_contable(
        conn, usuario, ip_cliente(request.scope), id_cuenta
    )
    return Response(status_code=204)


router.include_router(_cuentas_escritura_router)


# ---------------------------------------------------------------------------
# AC-03 · Asientos contables (consulta)
# ---------------------------------------------------------------------------
# Roles: CONTADOR, AUDITOR, ADMIN y SUPERVISOR (este registra asientos manuales, E4-04,
# y consulta solo su agencia operativa: agencia_consulta_asientos)
_ROLES_ASIENTOS = ["CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR"]
_asientos_router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles(*_ROLES_ASIENTOS))],
)
# Origen y estado: texto libre (se normaliza en el servicio), no un enum fijo,
# porque pueden aparecer valores nuevos.


_ERRORES_CON04: dict[int | str, dict[str, Any]] = {
    400: {
        **RESPUESTAS_ERROR[400],
        "description": (
            "RANGO_REQUERIDO: faltan fechaDesde o fechaHasta (o fecha). RANGO_INVALIDO: "
            "fechaHasta anterior a fechaDesde. RANGO_EXCEDIDO: más de "
            f"{service.MAX_DIAS_ASIENTOS} días. RANGO_MONTO_INVALIDO: montoMin mayor "
            "que montoMax. FECHA_INVALIDA, ORDEN_INVALIDO, PARAMETRO_INVALIDO o "
            "DATOS_INVALIDOS."
        ),
    }
}


@_asientos_router.get(
    "/asientos",
    operation_id="CON04",
    response_model=PageAsiento,
    dependencies=[
        Depends(
            solo_parametros(
                *filtros_asientos.NOMBRES,
                "page",
                "pageSize",
                "sort",
            )
        )
    ],
    responses=_ERRORES_CON04,
    openapi_extra={"x-roles": _ROLES_ASIENTOS},
)
def listar_asientos(
    conn: Db,
    usuario: Annotated[Usuario, Depends(require_auth)],
    fecha_desde: filtros_asientos.FechaDesde = None,
    fecha_hasta: filtros_asientos.FechaHasta = None,
    fecha: filtros_asientos.Fecha = None,
    origen: filtros_asientos.Origen = None,
    id_agencia: filtros_asientos.IdAgencia = None,
    estado: filtros_asientos.Estado = None,
    id_cuenta_contable: filtros_asientos.IdCuentaContable = None,
    numero_asiento: filtros_asientos.NumeroAsiento = None,
    id_transaccion: filtros_asientos.IdTransaccion = None,
    monto_min: filtros_asientos.MontoMin = None,
    monto_max: filtros_asientos.MontoMax = None,
    id_usuario: filtros_asientos.IdUsuario = None,
    page: Annotated[int, Query(ge=1, le=INT32_MAX)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    sort: Annotated[
        str | None, Query(max_length=40, description="campo,asc|desc")
    ] = None,
) -> Any:
    """CON-04 · Asientos de un rango (fechaDesde y fechaHasta, hasta 93 días) con
    filtros opcionales; por defecto fechaAsiento desc. Sin detalle.

    Trae los totales del periodo (todas las páginas, sin los ANULADO). Un asiento
    manual sin contabilizar (BORRADOR, PENDIENTE_APROBACION o ANULADO) muestra los
    totales de sus líneas de borrador, que pueden no cuadrar.
    """
    return service.listar_asientos(
        conn,
        fecha=fecha,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        origen=origen,
        id_agencia=agencia_consulta_asientos(usuario, id_agencia),
        estado=estado,
        id_cuenta_contable=id_cuenta_contable,
        numero_asiento=numero_asiento,
        id_transaccion=id_transaccion,
        monto_min=monto_min,
        monto_max=monto_max,
        id_usuario=id_usuario,
        page=page,
        page_size=page_size,
        sort=sort,
    )


@_asientos_router.get(
    "/asientos/{idAsiento}",
    operation_id="CON05",
    response_model=AsientoDetalle,
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": _ROLES_ASIENTOS},
)
def obtener_asiento(
    conn: Db,
    usuario: Annotated[Usuario, Depends(require_auth)],
    id_asiento: Annotated[int, Path(alias="idAsiento", ge=1, le=INT32_MAX)],
) -> Any:
    """CON-05 · Asiento con su detalle.

    Contabilizado o reversado: líneas de MovimientosContables ordenadas por
    IdMovimientoContable. Asiento manual sin contabilizar (BORRADOR,
    PENDIENTE_APROBACION o ANULADO): líneas del borrador en su orden, con el id de
    la línea del borrador en idMovimientoContable e idTransaccion en null.

    Incluye quién registró el asiento y, si es manual y está contabilizado, quién lo
    aprobó.
    """
    resultado = service.obtener_asiento(conn, id_asiento)
    agencia_consulta_asientos(usuario, resultado["id_agencia"])
    return {**resultado, **trazabilidad.consultar(conn, resultado)}


router.include_router(_asientos_router)


# ---------------------------------------------------------------------------
# E4-04 (#383) · Asientos manuales con aprobación y reverso
# ---------------------------------------------------------------------------
# Roles: escriben CONTADOR, ADMIN y SUPERVISOR (como las cuentas contables); el
# AUDITOR consulta con CON-04/05.
# La aprobación se resuelve en /aprobaciones (E0-08) y la hace otra persona:
# CON-ASIENTO-MANUAL y CON-ASIENTO-REVERSO (contabilidad/asientos_manuales.py).
@_asientos_router.get(
    "/apertura",
    operation_id="E408EstadoApertura",
    response_model=EstadoApertura,
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": _ROLES_ASIENTOS},
)
def consultar_apertura(conn: Db) -> Any:
    """E4-08 · Si falta el asiento de apertura o la confirmación de inicio desde cero."""
    return apertura.consultar(conn)


_ROLES_ASIENTOS_MANUALES = ["CONTADOR", "ADMIN", "SUPERVISOR"]
_asientos_manuales_router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_roles(*_ROLES_ASIENTOS_MANUALES)),
        Depends(solo_parametros()),
    ],
)
IdAsiento = Annotated[int, Path(alias="idAsiento", ge=1, le=INT32_MAX)]

_ASIENTO_NO_EXISTE = {404: _error(404, "ASIENTO_NO_ENCONTRADO: el asiento no existe.")}
_NO_EDITABLE = (
    "ASIENTO_NO_EDITABLE: el asiento no está en BORRADOR (ya se envió, se "
    "contabilizó o se anuló)."
)
_SIN_PERMISO_Y_AUTOAPROBACION = _error(
    403,
    "SIN_PERMISO: el rol no es CONTADOR, ADMIN ni SUPERVISOR. La aprobación la resuelve otra persona en "
    "POST /aprobaciones/{idSolicitud}/aprobar: quien envió la solicitud recibe "
    "403 APROBADOR_ES_SOLICITANTE si intenta aprobarla; en el envío de un asiento, "
    "también quien lo registró.",
)
_PENDIENTE_APROBACION = {
    "model": SolicitudAceptada,
    "description": "Pendiente de aprobación en E0-08 (/aprobaciones).",
}
# Al guardar (POST y PUT) se validan las cuentas, la agencia y el período; el cuadre,
# al enviar. Los triggers de las líneas solo corren al aprobar.
_AGENCIA_DE_ESCRITURA = (
    "SIN_PERMISO: el rol no es CONTADOR, ADMIN ni SUPERVISOR. "
    "AGENCIA_OPERATIVA_REQUERIDA: con alcance parcial, solo la agencia operativa. "
    "USUARIO_INTERNO_NO_VINCULADO: el usuario no está vinculado (KeyUsuario)."
)
_PERIODO = (
    "PERIODO_CONTABLE_NO_ABIERTO: el día contable del borrador no es hábil o su mes "
    "está cerrado."
)
_CUENTAS_AL_GUARDAR = (
    "CUENTA_CONTABLE_NO_HABILITADA: una cuenta no existe, está inactiva, no es "
    f"imputable o tiene subcuentas. {_PERIODO}"
)
_DATOS_AL_GUARDAR = (
    "CUENTA_SOLO_AUTOMATICA: una cuenta solo admite asientos automáticos. "
    "AGENCIA_INVALIDA: la agencia no existe o no está activa."
)


@_asientos_manuales_router.post(
    "/asientos",
    operation_id="E404Crear",
    status_code=201,
    response_model=AsientoManualCreado,
    responses={
        403: _error(403, _AGENCIA_DE_ESCRITURA),
        409: _error(409, _CUENTAS_AL_GUARDAR),
        422: _error(422, _DATOS_AL_GUARDAR),
    },
    openapi_extra={"x-roles": _ROLES_ASIENTOS_MANUALES},
)
def crear_asiento_manual(
    conn: Db,
    datos: AsientoManual,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    request: Request,
) -> Any:
    """Asiento manual en BORRADOR con la fecha contable vigente (no cambia al aprobar).

    Puede guardarse incompleto o sin cuadrar: el mínimo de dos líneas y débitos =
    créditos se exigen al enviarlo. Las cuentas, la agencia y el período se validan
    al guardar y otra vez al enviar.
    """
    actor = exigir_id_interno(id_interno)
    return service.crear_asiento_manual(
        conn, datos, usuario, actor, ip_cliente(request.scope)
    )


@_asientos_manuales_router.put(
    "/asientos/{idAsiento}",
    operation_id="E404Editar",
    response_model=Asiento,
    responses={
        **_ASIENTO_NO_EXISTE,
        403: _error(403, _AGENCIA_DE_ESCRITURA),
        409: _error(409, f"{_NO_EDITABLE} {_CUENTAS_AL_GUARDAR}"),
        422: _error(422, _DATOS_AL_GUARDAR),
    },
    openapi_extra={"x-roles": _ROLES_ASIENTOS_MANUALES},
)
def editar_asiento_manual(
    conn: Db,
    id_asiento: IdAsiento,
    datos: AsientoManual,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    request: Request,
) -> Any:
    """Reemplaza concepto, agencia y líneas del borrador; 200 con el asiento.

    La fecha contable del borrador no cambia.
    """
    exigir_id_interno(id_interno)
    return service.editar_asiento_manual(
        conn, id_asiento, datos, usuario, ip_cliente(request.scope)
    )


@_asientos_manuales_router.post(
    "/asientos/{idAsiento}/envio",
    operation_id="E404Envio",
    status_code=202,
    response_model=SolicitudAceptada,
    responses={
        202: _PENDIENTE_APROBACION,
        403: _error(
            403,
            f"{_SIN_PERMISO_Y_AUTOAPROBACION['description']} "
            "AGENCIA_OPERATIVA_REQUERIDA: con alcance parcial, solo la agencia "
            "operativa.",
        ),
        **_ASIENTO_NO_EXISTE,
        409: _error(
            409,
            f"{_NO_EDITABLE} Mientras la solicitud está en curso no se edita ni se "
            "anula. CUENTA_CONTABLE_NO_HABILITADA: una cuenta no existe, está "
            "inactiva, no es imputable o tiene subcuentas. "
            "PERIODO_CONTABLE_NO_ABIERTO: el día o el mes contable no están abiertos. "
            "SOLICITUD_YA_PENDIENTE: ya hay una solicitud en curso.",
        ),
        422: _error(
            422,
            "ASIENTO_NO_CUADRA: tiene menos de dos líneas o los débitos no suman lo "
            "mismo que los créditos. CUENTA_SOLO_AUTOMATICA: una cuenta solo admite "
            "asientos automáticos. AGENCIA_INVALIDA: la agencia no existe o no está "
            "activa.",
        ),
    },
    openapi_extra={"x-roles": _ROLES_ASIENTOS_MANUALES},
)
def enviar_asiento_manual(
    conn: Db,
    id_asiento: IdAsiento,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    request: Request,
) -> Any:
    """Valida el borrador otra vez (cuentas, agencia, día y mes) y exige el cuadre; lo
    deja PENDIENTE_APROBACION con la solicitud CON-ASIENTO-MANUAL; 202.

    Un asiento PENDIENTE cuya solicitud ya no está en curso vuelve a BORRADOR y se
    puede enviar de nuevo.
    """
    from app.modules.aprobaciones import router as aprobaciones

    exigir_id_interno(id_interno)
    return service.enviar_asiento_manual(
        conn,
        id_asiento,
        usuario,
        ip_cliente(request.scope),
        aprobaciones.contexto(request, usuario),
    )


@_asientos_manuales_router.post(
    "/asientos/{idAsiento}/anulacion",
    operation_id="E404Anulacion",
    response_model=Asiento,
    responses={
        **_ASIENTO_NO_EXISTE,
        403: _error(403, _AGENCIA_DE_ESCRITURA),
        409: _error(409, f"{_NO_EDITABLE} {_PERIODO}"),
    },
    openapi_extra={"x-roles": _ROLES_ASIENTOS_MANUALES},
)
def anular_asiento_manual(
    conn: Db,
    id_asiento: IdAsiento,
    datos: MotivoAsientoManual,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    request: Request,
) -> Any:
    """Anula un borrador: queda ANULADO con su número provisional; 200 con el asiento."""
    actor = exigir_id_interno(id_interno)
    return service.anular_asiento_manual(
        conn, id_asiento, datos, usuario, actor, ip_cliente(request.scope)
    )


@_asientos_manuales_router.post(
    "/asientos/{idAsiento}/reverso",
    operation_id="CON06Reverso",
    status_code=202,
    response_model=SolicitudAceptada,
    responses={
        202: _PENDIENTE_APROBACION,
        403: _error(
            403,
            f"{_SIN_PERMISO_Y_AUTOAPROBACION['description']} "
            "AGENCIA_OPERATIVA_REQUERIDA: con alcance parcial, solo la agencia "
            "operativa.",
        ),
        **_ASIENTO_NO_EXISTE,
        409: _error(
            409,
            "ASIENTO_DE_OPERACION: el asiento no es manual; se reversa desde la "
            "operación de origen. ASIENTO_YA_REVERSADO: ya tiene reverso. "
            "ASIENTO_NO_REVERSABLE: no es un original CONTABILIZADO. "
            "PERIODO_CONTABLE_NO_ABIERTO: el día o el mes contable de hoy no están "
            "abiertos. CUENTA_CONTABLE_NO_HABILITADA: una cuenta del asiento ya no "
            "está habilitada. SOLICITUD_YA_PENDIENTE: ya hay un reverso en curso.",
        ),
        422: _error(
            422,
            "CUENTA_SOLO_AUTOMATICA: una cuenta del asiento solo admite asientos "
            "automáticos.",
        ),
    },
    openapi_extra={"x-roles": _ROLES_ASIENTOS_MANUALES},
)
def reversar_asiento_manual(
    conn: Db,
    id_asiento: IdAsiento,
    datos: MotivoAsientoManual,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    request: Request,
) -> Any:
    """CON-06 · Pide el reverso de un asiento manual contabilizado; 202 con la
    solicitud CON-ASIENTO-REVERSO.

    Al aprobarse se registra el asiento espejo en el día contable vigente (se
    contabiliza con saldos) y el original queda REVERSADO.
    """
    from app.modules.aprobaciones import router as aprobaciones

    exigir_id_interno(id_interno)
    return service.reversar_asiento_manual(
        conn,
        id_asiento,
        datos,
        usuario,
        ip_cliente(request.scope),
        aprobaciones.contexto(request, usuario),
    )


@_asientos_manuales_router.post(
    "/apertura/confirmacion",
    operation_id="E408ConfirmarInicio",
    status_code=204,
    responses={
        403: _error(
            403,
            "SIN_PERMISO: el rol no es CONTADOR, ADMIN ni SUPERVISOR. "
            "USUARIO_INTERNO_NO_VINCULADO: el usuario no está vinculado (KeyUsuario).",
        ),
        409: _error(
            409,
            "APERTURA_YA_REGISTRADA: hay un asiento de apertura contabilizado. "
            "APERTURA_YA_CONFIRMADA: el inicio desde cero ya está confirmado.",
        ),
    },
    openapi_extra={"x-roles": _ROLES_ASIENTOS_MANUALES},
)
def confirmar_inicio_sin_apertura(
    conn: Db, usuario: UsuarioActual, id_interno: IdInterno, request: Request
) -> None:
    """E4-08 · Confirma que la cooperativa empieza desde cero, sin asiento de apertura.

    Mientras no haya confirmación ni asiento de apertura contabilizado, las operaciones
    de dinero responden 409 APERTURA_REQUERIDA.
    """
    exigir_id_interno(id_interno)
    apertura.confirmar_inicio_sin_apertura(conn, usuario, ip_cliente(request.scope))


router.include_router(_asientos_manuales_router)

router.include_router(importaciones.router)
