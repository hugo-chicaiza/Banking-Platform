from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import ConfigDict, Field
from sqlalchemy import Connection

from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    problema,
    solo_parametros,
)
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database import entidad
from app.core.database.db import cooperativa, get_engine
from app.core.pdf import respuesta_pdf, respuestas_pdf
from app.core.security import audit, mfa
from app.core.security.auth import (
    Usuario,
    UsuarioAuditoria,
    require_auth,
    require_roles,
)
from app.core.security.operador import (
    agencia_de_consulta,
    agencia_de_lectura_de_cuentas,
    auditar,
    encolar_evento,
    exigir_id_interno,
)
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.clientes.schemas import DesafioRevelacion
from app.modules.cuentas import (
    autorizados,
    cambio_subproducto,
    estado_operativo,
    intereses,
    service,
)
from app.modules.cuentas.formulario import formulario_apertura
from app.modules.cuentas.schemas import (
    AnularApertura,
    AutorizadoCuenta,
    AutorizadoCuentaCreate,
    BuscarCuentas,
    Cuenta,
    CuentaDetalle,
    CuentaEstadoUpdate,
    CuentaPendienteCreate,
    CupoEfectivo,
    CupoSolicitado,
    EstadoCuenta,
    EventoCuenta,
    PageCuenta,
    PageCupoHistorial,
    PageMovimientoCuenta,
    SaldoCuenta,
)
from app.modules.parametros.service import hoy
from app.modules.seguridad import funciones

router = APIRouter(
    tags=["cuentas"],
    dependencies=[Depends(require_auth)],
)

Db = Annotated[Connection, Depends(cooperativa)]
AperturadorCuenta = Annotated[Usuario, Depends(require_roles("ASESOR", "ADMIN"))]

# ---------------------------------------------------------------------------
# CTA-01 · POST /api/v1/cuentas
# ---------------------------------------------------------------------------
# Roles: ASESOR, ADMIN
_apertura_router = APIRouter(
    route_class=ProblemDetailsRoute, responses=RESPUESTAS_ERROR
)


@_apertura_router.post(
    "",
    operation_id="CTA01",
    response_model=Cuenta,
    status_code=201,
    openapi_extra={"x-roles": ["ASESOR", "ADMIN"]},
)
def abrir_cuenta(
    payload: CuentaPendienteCreate,
    usuario: AperturadorCuenta,
    creado_por: UsuarioAuditoria,
    conn: Db,
    request: Request,
) -> Cuenta:
    """Abre una cuenta pendiente del primer depósito en la agencia activa."""
    agencia = usuario.agencia()
    if agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    with auditar(
        "CTA_APERTURA",
        "Cuentas.Cuenta",
        usuario,
        ip_cliente(request.scope),
        "Apertura pendiente",
    ) as registro:
        return service.abrir_cuenta_pendiente(
            conn, payload, agencia, creado_por, registro=registro
        )


@_apertura_router.get(
    "/{idCuenta}/formulario-apertura",
    operation_id="CTAFormularioApertura",
    responses=respuestas_pdf("Formulario de apertura de cuenta"),
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": ["ASESOR", "ADMIN"]},
)
def descargar_formulario_apertura(
    idCuenta: Annotated[int, Path(gt=0, le=2147483647)],
    usuario: AperturadorCuenta,
    conn: Db,
) -> Response:
    agencia = usuario.agencia()
    if agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    contenido = formulario_apertura(conn, idCuenta, agencia, usuario.nombre)
    return respuesta_pdf(contenido, f"formulario-apertura-{idCuenta}.pdf")


@_apertura_router.post(
    "/{idCuenta}/anulacion",
    operation_id="CTAAnularApertura",
    response_model=Cuenta,
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": ["ASESOR", "ADMIN"]},
)
def anular_apertura(
    idCuenta: Annotated[int, Path(gt=0, le=2147483647)],
    datos: AnularApertura,
    usuario: AperturadorCuenta,
    actor: UsuarioAuditoria,
    conn: Db,
    request: Request,
) -> Cuenta:
    agencia = usuario.agencia()
    if agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    with auditar(
        "CTA_ANULACION",
        "Cuentas.Cuenta",
        usuario,
        ip_cliente(request.scope),
        "Anulacion manual",
    ) as registro:
        registro.id_registro = str(idCuenta)
        return service.anular_apertura(
            conn, idCuenta, agencia, datos.motivo, actor, registro=registro
        )


@_apertura_router.post(
    "/{idCuenta}/autorizados",
    operation_id="CTAAgregarAutorizado",
    response_model=AutorizadoCuenta,
    status_code=201,
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": ["ASESOR", "ADMIN"]},
)
def agregar_autorizado(
    idCuenta: Annotated[int, Path(gt=0, le=2147483647)],
    datos: AutorizadoCuentaCreate,
    usuario: AperturadorCuenta,
    actor: UsuarioAuditoria,
    conn: Db,
) -> AutorizadoCuenta:
    agencia = usuario.agencia()
    if agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    return autorizados.agregar(conn, idCuenta, agencia, datos, actor)


@_apertura_router.post(
    "/{idCuenta}/autorizados/{idAut}/fin",
    operation_id="CTAFinalizarAutorizado",
    status_code=204,
    response_class=Response,
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": ["ASESOR", "ADMIN"]},
)
def finalizar_autorizado(
    idCuenta: Annotated[int, Path(gt=0, le=2147483647)],
    idAut: Annotated[int, Path(gt=0, le=2147483647)],
    usuario: AperturadorCuenta,
    conn: Db,
) -> Response:
    agencia = usuario.agencia()
    if agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    autorizados.finalizar(conn, idCuenta, idAut, agencia)
    return Response(status_code=204)


_ROLES_CONSULTA = ["ASESOR", "CAJERO", "SUPERVISOR", "ADMIN", "CUMPLIMIENTO"]


def _agencia_de_la_lectura(conn: Connection, usuario: Usuario, id_cuenta: int) -> str:
    """Agencia activa; para el cajero, la de la cuenta (lee toda la cooperativa)."""
    if "CAJERO" in usuario.roles:
        agencia_de_lectura_de_cuentas(usuario, None)
        return service.obtener_cuenta(conn, id_cuenta).id_agencia
    agencia = usuario.agencia()
    if agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    return agencia


def _filtros_auditados(**filtros: object) -> str:
    """Qué se filtró. De los números de cuenta solo consta que se usaron."""
    return " ".join(
        f"{nombre}={'si' if nombre.startswith('numero') else valor}"
        for nombre, valor in filtros.items()
        if valor is not None
    )


_consultas_router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles(*_ROLES_CONSULTA))],
)


@_consultas_router.get(
    "/{idCuenta}/autorizados",
    operation_id="CTAConsultarAutorizados",
    response_model=list[AutorizadoCuenta],
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": _ROLES_CONSULTA},
)
def listar_autorizados(
    idCuenta: Annotated[int, Path(gt=0, le=2147483647)],
    usuario: Annotated[Usuario, Depends(require_auth)],
    conn: Db,
    request: Request,
    response: Response,
) -> list[AutorizadoCuenta]:
    response.headers["Cache-Control"] = "no-store"
    with auditar(
        "CTA_CONSULTA",
        "Cuentas.Cuenta",
        usuario,
        ip_cliente(request.scope),
        "Autorizados",
        str(idCuenta),
    ):
        return service.listar_autorizados(
            conn, idCuenta, _agencia_de_la_lectura(conn, usuario, idCuenta)
        )


@_consultas_router.get(
    "/{idCuenta}/eventos",
    operation_id="CTAConsultarEventos",
    response_model=list[EventoCuenta],
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": _ROLES_CONSULTA},
)
def listar_eventos(
    idCuenta: Annotated[int, Path(gt=0, le=2147483647)],
    usuario: Annotated[Usuario, Depends(require_auth)],
    conn: Db,
    request: Request,
    response: Response,
) -> list[EventoCuenta]:
    response.headers["Cache-Control"] = "no-store"
    with auditar(
        "CTA_CONSULTA",
        "Cuentas.Cuenta",
        usuario,
        ip_cliente(request.scope),
        "Eventos",
        str(idCuenta),
    ):
        return service.listar_eventos(
            conn, idCuenta, _agencia_de_la_lectura(conn, usuario, idCuenta)
        )


LectorCuenta = Annotated[Usuario, Depends(require_auth)]


@_consultas_router.get(
    "",
    operation_id="CTA02Listado",
    response_model=PageCuenta,
    dependencies=[
        Depends(
            solo_parametros(
                "idCliente", "estado", "idAgencia", "page", "pageSize", "sort"
            )
        )
    ],
    openapi_extra={"x-roles": _ROLES_CONSULTA},
)
def listar_cuentas(
    conn: Db,
    usuario: LectorCuenta,
    request: Request,
    response: Response,
    id_cliente: Annotated[
        int | None, Query(alias="idCliente", gt=0, le=2147483647)
    ] = None,
    estado: EstadoCuenta | None = None,
    id_agencia: Annotated[
        str | None, Query(alias="idAgencia", min_length=3, max_length=3)
    ] = None,
    page: Annotated[int, Query(ge=1, le=21474836)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    sort: Annotated[str | None, Query(max_length=40)] = None,
) -> PageCuenta:
    """Lista cuentas con filtros no sensibles."""
    response.headers["Cache-Control"] = "no-store"
    with auditar(
        "CTA_CONSULTA", "Cuentas.Cuenta", usuario, ip_cliente(request.scope), "Listado"
    ) as evento:
        evento.detalle = _filtros_auditados(
            idCliente=id_cliente, estado=estado, idAgencia=id_agencia
        )
        return service.listar_cuentas(
            conn,
            id_cliente=id_cliente,
            estado=estado,
            id_agencia=agencia_de_lectura_de_cuentas(usuario, id_agencia),
            page=page,
            page_size=page_size,
            sort=sort,
        )


@_consultas_router.post(
    "/busqueda",
    operation_id="CTA02",
    response_model=PageCuenta,
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": _ROLES_CONSULTA},
)
def buscar_cuentas(
    datos: BuscarCuentas,
    conn: Db,
    usuario: LectorCuenta,
    request: Request,
    response: Response,
) -> PageCuenta:
    """Busca cuentas por filtros exactos enviados en el cuerpo.

    En ventanilla, la búsqueda por número exacto y sin filtro de agencia abarca
    la cooperativa. La respuesta identifica la agencia de origen de la cuenta.
    """
    response.headers["Cache-Control"] = "no-store"
    with auditar(
        "CTA_CONSULTA", "Cuentas.Cuenta", usuario, ip_cliente(request.scope), "Busqueda"
    ) as evento:
        filtros = evento.detalle = _filtros_auditados(
            idCliente=datos.id_cliente,
            estado=datos.estado,
            idAgencia=datos.id_agencia,
            numeroCuenta=datos.numero_cuenta,
            numeroAnterior=datos.numero_anterior,
        )
        agencia = agencia_de_lectura_de_cuentas(usuario, datos.id_agencia)
        resultado = service.listar_cuentas(
            conn,
            id_cliente=datos.id_cliente,
            numero_cuenta=datos.numero_cuenta,
            numero_anterior=datos.numero_anterior,
            estado=datos.estado,
            id_agencia=agencia,
            page=datos.page,
            page_size=datos.page_size,
            sort=datos.sort,
        )
        evento.detalle = f"{filtros} resultados={len(resultado.items)}"
        return resultado


@_consultas_router.get(
    "/{idCuenta}",
    operation_id="CTA03",
    response_model=CuentaDetalle,
    openapi_extra={"x-roles": _ROLES_CONSULTA},
)
def obtener_cuenta(
    idCuenta: Annotated[int, Path(gt=0, le=2147483647)],
    conn: Db,
    usuario: LectorCuenta,
    request: Request,
    response: Response,
) -> CuentaDetalle:
    """Detalle de cuenta en cualquier estado (CTA-03 / A-02).

    `idMoneda` es siempre 840 porque la cooperativa opera exclusivamente en USD.
    """
    response.headers["Cache-Control"] = "no-store"
    with auditar(
        "CTA_CONSULTA",
        "Cuentas.Cuenta",
        usuario,
        ip_cliente(request.scope),
        "Detalle",
        str(idCuenta),
    ):
        return service.obtener_detalle(
            conn, idCuenta, agencia=agencia_de_lectura_de_cuentas(usuario, None)
        )


@_consultas_router.get(
    "/{idCuenta}/intereses",
    operation_id="CTAIntereses",
    response_model=intereses.ResumenInteresesCuenta,
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": _ROLES_CONSULTA},
)
def consultar_intereses(
    idCuenta: Annotated[int, Path(gt=0, le=2147483647)],
    conn: Db,
    usuario: LectorCuenta,
    request: Request,
    response: Response,
) -> intereses.ResumenInteresesCuenta:
    """Consulta el importe pendiente y los últimos períodos de intereses de ahorro."""
    response.headers["Cache-Control"] = "no-store"
    with auditar(
        "CTA_CONSULTA",
        "Cuentas.Cuenta",
        usuario,
        ip_cliente(request.scope),
        "Intereses",
        str(idCuenta),
    ):
        return intereses.resumen(
            conn, idCuenta, _agencia_de_la_lectura(conn, usuario, idCuenta)
        )


@_consultas_router.get(
    "/{idCuenta}/saldo",
    operation_id="CTA04",
    response_model=SaldoCuenta,
    openapi_extra={"x-roles": _ROLES_CONSULTA},
)
def obtener_saldo(
    idCuenta: Annotated[int, Path(gt=0, le=2147483647)],
    conn: Db,
    usuario: LectorCuenta,
    request: Request,
    response: Response,
) -> SaldoCuenta:
    """Saldo contable, retenido y disponible de la cuenta (CTA-04 / A-02).

    `idMoneda` es siempre 840 porque la cooperativa opera exclusivamente en USD.
    """
    response.headers["Cache-Control"] = "no-store"
    with auditar(
        "CTA_CONSULTA",
        "Cuentas.Cuenta",
        usuario,
        ip_cliente(request.scope),
        "Saldo",
        str(idCuenta),
    ):
        return service.obtener_saldo(
            conn, idCuenta, agencia=agencia_de_lectura_de_cuentas(usuario, None)
        )


@_consultas_router.get(
    "/{idCuenta}/movimientos",
    operation_id="CTA06",
    response_model=PageMovimientoCuenta,
    dependencies=[
        Depends(
            solo_parametros(
                "desde", "hasta", "tipoTransaccion", "page", "pageSize", "sort"
            )
        )
    ],
    openapi_extra={"x-roles": _ROLES_CONSULTA},
)
def listar_movimientos(
    idCuenta: Annotated[int, Path(gt=0, le=2147483647)],
    conn: Db,
    usuario: LectorCuenta,
    request: Request,
    response: Response,
    desde: date,
    hasta: date,
    tipo_transaccion: Annotated[
        str | None, Query(alias="tipoTransaccion", min_length=1, max_length=30)
    ] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    sort: Annotated[str | None, Query(max_length=40)] = None,
) -> PageMovimientoCuenta:
    """Movimientos propios de la cuenta, por fecha contable inclusiva (CTA-06)."""
    response.headers["Cache-Control"] = "no-store"
    with auditar(
        "CTA_CONSULTA",
        "Cuentas.Cuenta",
        usuario,
        ip_cliente(request.scope),
        "Movimientos",
        str(idCuenta),
    ):
        return service.listar_movimientos(
            conn,
            idCuenta,
            desde=desde,
            agencia=agencia_de_lectura_de_cuentas(usuario, None),
            hasta=hasta,
            tipo_transaccion=tipo_transaccion,
            page=page,
            page_size=page_size,
            sort=sort,
        )


_revelacion_router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles("SUPERVISOR", "CUMPLIMIENTO"))],
)


class PruebaNumero(CamelModel):
    model_config = ConfigDict(extra="forbid")
    id_desafio: str = Field(max_length=100, pattern=r"^[A-Za-z0-9_]+$")
    comprobante: str = Field(min_length=1, max_length=200)
    codigo: str = Field(pattern=r"^[0-9]{6}$")


class NumeroRevelado(CamelModel):
    id_cuenta: int
    numero_cuenta: str


_ACCION_NUMERO = "cuentas.verNumero"


def _para_revelar(
    conn: Connection, usuario: Usuario, id_cuenta: int
) -> tuple[str, str]:
    if "cuentas-ver-numero" not in usuario.permisos or not {
        _ACCION_NUMERO,
        "cuentas.consultar",
    }.issubset(funciones.efectivos(usuario).funciones):
        raise problema(403, "SIN_PERMISO", "No puede revelar este número.")
    cuenta = service.obtener_cuenta(
        conn, id_cuenta, agencia=agencia_de_consulta(usuario, None)
    )
    return f"{entidad.id_actual()}:{id_cuenta}", cuenta.numero_cuenta


@_revelacion_router.post(
    "/{idCuenta}/revelacion/desafio",
    operation_id="CTANumeroDesafio",
    openapi_extra={
        "x-roles": ["SUPERVISOR", "CUMPLIMIENTO"],
        "x-permissions": ["cuentas-ver-numero"],
    },
)
def desafio_numero(
    idCuenta: Annotated[int, Path(gt=0, le=2147483647)],
    usuario: LectorCuenta,
    conn: Db,
    response: Response,
) -> DesafioRevelacion:
    response.headers["Cache-Control"] = "no-store"
    recurso, _ = _para_revelar(conn, usuario, idCuenta)
    reto = mfa.pedir_desafio(usuario, _ACCION_NUMERO, recurso)
    return DesafioRevelacion(
        id_desafio=reto.id_desafio,
        comprobante=reto.comprobante,
        expira_en=reto.expira_en,
    )


@_revelacion_router.post(
    "/{idCuenta}/revelacion",
    operation_id="CTANumeroRevelar",
    openapi_extra={
        "x-roles": ["SUPERVISOR", "CUMPLIMIENTO"],
        "x-permissions": ["cuentas-ver-numero"],
    },
)
def revelar_numero(
    idCuenta: Annotated[int, Path(gt=0, le=2147483647)],
    datos: PruebaNumero,
    usuario: LectorCuenta,
    conn: Db,
    response: Response,
    request: Request,
) -> NumeroRevelado:
    response.headers["Cache-Control"] = "no-store"
    recurso, numero = _para_revelar(conn, usuario, idCuenta)
    actor = exigir_id_interno(usuario.interno())
    valido = mfa.verificar(
        usuario,
        _ACCION_NUMERO,
        recurso,
        datos.id_desafio,
        datos.comprobante,
        datos.codigo,
    )
    with get_engine("seguridad").begin() as seg:
        audit.registrar_en_transaccion(
            seg,
            audit.EventoAuditoria(
                "CTA_CONSULTA",
                "Cuentas.Cuenta",
                str(idCuenta),
                "Exitoso" if valido else "Fallido",
                actor,
                ip_cliente(request.scope),
                "Revelación individual de número",
                roles=usuario.roles_texto(),
                sesion=usuario.id_sesion,
            ),
        )
    if not valido:
        raise problema(403, "MFA_INVALIDO", "Verificación incorrecta.")
    return NumeroRevelado(id_cuenta=idCuenta, numero_cuenta=numero)


router.include_router(_revelacion_router, prefix="/cuentas")
router.include_router(_apertura_router, prefix="/cuentas")
router.include_router(_consultas_router, prefix="/cuentas")


_ROLES_ESTADO_CUPOS = ["ASESOR", "SUPERVISOR", "ADMIN"]
_ROLES_MODIFICAR_CUPO = ["ASESOR", "SUPERVISOR", "ADMIN"]
_ROLES_HISTORIAL_CUPO = ["SUPERVISOR", "AUDITOR", "ADMIN"]
LectorCupos = Annotated[Usuario, Depends(require_roles(*_ROLES_ESTADO_CUPOS))]
_ROLES_ESTADO = ["ASESOR", "SUPERVISOR", "CUMPLIMIENTO"]
GestorEstado = Annotated[Usuario, Depends(require_roles(*_ROLES_ESTADO))]
GestorCupo = Annotated[Usuario, Depends(require_roles(*_ROLES_MODIFICAR_CUPO))]
AuditorCupo = Annotated[Usuario, Depends(require_roles(*_ROLES_HISTORIAL_CUPO))]
IdRecurso = Annotated[int, Path(gt=0, le=2147483647)]
_gestion_router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses={
        **RESPUESTAS_ERROR,
        503: {**RESPUESTAS_ERROR[500], "description": "Service Unavailable"},
    },
)


@_gestion_router.patch(
    "/{idCuenta}/estado",
    operation_id="CTA05",
    response_model=Cuenta,
    dependencies=[Depends(solo_parametros())],
    responses={202: {"model": SolicitudAceptada}},
    openapi_extra={"x-roles": _ROLES_ESTADO},
)
def cambiar_estado_cuenta(
    idCuenta: IdRecurso,
    payload: CuentaEstadoUpdate,
    request: Request,
    usuario: GestorEstado,
    modificado_por: UsuarioAuditoria,
    conn: Db,
) -> Cuenta | Response:
    agencia = usuario.agencia()
    if agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    if payload.estado not in {"ACTIVA", "BLOQUEADA"}:
        raise problema(
            409, "TRANSICION_INVALIDA", "El cambio de estado no está permitido."
        )
    actual = service.obtener_cuenta(conn, idCuenta)
    if actual.id_agencia != agencia:
        raise problema(
            404, "CUENTA_NO_ENCONTRADA", "La cuenta no existe en la agencia."
        )
    if payload.estado == "BLOQUEADA" and {"SUPERVISOR", "CUMPLIMIENTO"}.intersection(
        usuario.roles
    ):
        estado_operativo.bloquear(
            conn, idCuenta, agencia, payload.motivo, modificado_por
        )
    elif (
        payload.estado == "ACTIVA"
        and actual.estado == "BLOQUEADA"
        and "SUPERVISOR" in usuario.roles
    ):
        conn.rollback()
        solicitud = aprobaciones.servicio().solicitar(
            aprobaciones.actual(usuario),
            estado_operativo.CODIGO,
            Objetivo("Cuenta", str(idCuenta), agencia),
            {"motivo": payload.motivo},
            hoy(),
            aprobaciones.contexto(request, usuario),
        )
        aceptada = SolicitudAceptada(id_solicitud=solicitud)
        return Response(
            aceptada.model_dump_json(by_alias=True),
            status_code=202,
            media_type="application/json",
        )
    elif (
        payload.estado == "ACTIVA"
        and actual.estado == "INACTIVA"
        and "ASESOR" in usuario.roles
    ):
        if payload.documento_verificado is None:
            raise problema(
                422, "DOCUMENTO_REQUERIDO", "Confirme el documento verificado."
            )
        estado_operativo.reactivar(
            conn,
            idCuenta,
            agencia,
            payload.documento_verificado,
            modificado_por,
            payload.motivo,
        )
    else:
        if (actual.estado, payload.estado) in {
            ("ACTIVA", "BLOQUEADA"),
            ("BLOQUEADA", "ACTIVA"),
            ("INACTIVA", "ACTIVA"),
        }:
            raise problema(
                403, "SIN_PERMISO", "No tiene permiso para cambiar ese estado."
            )
        raise problema(
            409, "TRANSICION_INVALIDA", "El cambio de estado no está permitido."
        )
    resultado = service.obtener_cuenta(conn, idCuenta)
    accion = "CTA_BLOQUEO" if payload.estado == "BLOQUEADA" else "CTA_REACTIVACION"
    try:
        encolar_evento(
            conn,
            codigo=accion,
            sujeto=usuario.id_usuario,
            organizacion=usuario.id_organizacion,
            roles=list(usuario.roles),
            agencia=agencia,
            sesion=usuario.id_sesion or "",
            origen=ip_cliente(request.scope),
            canal="API",
            tabla="Cuentas.Cuenta",
            id_objetivo=str(idCuenta),
            descripcion="Cambio de estado de cuenta",
            cambios={
                "antes": {"estado": actual.estado},
                "despues": {"estado": resultado.estado},
            },
            id_interno=modificado_por,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return resultado


@_gestion_router.get("/catalogos/motivos-bloqueo", operation_id="CTAMotivosBloqueo")
def motivos_bloqueo(usuario: GestorEstado, conn: Db) -> list[dict]:
    return estado_operativo.motivos_bloqueo(conn)


def _agencia_de_cupos(usuario: Usuario) -> str | None:
    """Supervisor y administrador trabajan con toda la cooperativa; el asesor, con su agencia."""
    if {"SUPERVISOR", "ADMIN"}.intersection(usuario.roles):
        return None
    agencia = usuario.agencia()
    if agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    return agencia


@_gestion_router.get(
    "/{idCuenta}/cupos",
    operation_id="CTA07",
    response_model=list[CupoEfectivo],
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": _ROLES_ESTADO_CUPOS},
)
def obtener_cupos(
    idCuenta: IdRecurso, usuario: LectorCupos, conn: Db
) -> list[CupoEfectivo]:
    """Cupos vigentes y consumo en Ecuador para los roles internos publicados."""
    return service.obtener_cupos(conn, idCuenta, _agencia_de_cupos(usuario))


@_gestion_router.put(
    "/{idCuenta}/cupos/{idCanal}",
    operation_id="CTA08",
    response_model=CupoEfectivo,
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": _ROLES_MODIFICAR_CUPO},
)
def actualizar_cupo(
    idCuenta: IdRecurso,
    idCanal: IdRecurso,
    payload: CupoSolicitado,
    request: Request,
    usuario: GestorCupo,
    modificado_por: UsuarioAuditoria,
    conn: Db,
) -> CupoEfectivo:
    """Guarda cupo e historial en una transacción y devuelve el cupo vigente."""
    return service.actualizar_cupo(
        conn,
        idCuenta,
        idCanal,
        payload,
        modificado_por,
        agencia=_agencia_de_cupos(usuario),
        usuario=usuario,
        ip=ip_cliente(request.scope),
    )


@_gestion_router.get(
    "/{idCuenta}/cupos/{idCanal}/historial",
    operation_id="CTA09",
    response_model=PageCupoHistorial,
    dependencies=[Depends(solo_parametros("page", "pageSize", "sort"))],
    openapi_extra={"x-roles": _ROLES_HISTORIAL_CUPO},
)
def obtener_historial_cupo(
    idCuenta: IdRecurso,
    idCanal: IdRecurso,
    usuario: AuditorCupo,
    conn: Db,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    sort: Annotated[
        str | None,
        Query(
            max_length=40,
            description="fechaModificacion o idCupoModHis, seguido de ,asc o ,desc",
        ),
    ] = None,
) -> PageCupoHistorial:
    return service.obtener_historial_cupo(
        conn,
        idCuenta,
        idCanal,
        page=page,
        page_size=page_size,
        sort=sort,
    )


_cambio_router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(solo_parametros())],
)
AsesorCambio = Annotated[Usuario, Depends(require_roles(*cambio_subproducto.ROLES))]


def _objetivo_cambio(id_cuenta: int, usuario: Usuario) -> Objetivo:
    agencia = usuario.agencia()
    if agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    return Objetivo("Cuenta", str(id_cuenta), agencia)


@_cambio_router.get(
    "/{idCuenta}/subproductos-destino",
    operation_id="CTASubproductosDestino",
    openapi_extra={"x-roles": list(cambio_subproducto.ROLES)},
)
def destinos_subproducto(
    idCuenta: IdRecurso, usuario: AsesorCambio, conn: Db
) -> cambio_subproducto.Comparacion:
    return cambio_subproducto.destinos(conn, _objetivo_cambio(idCuenta, usuario), hoy())


@_cambio_router.post(
    "/{idCuenta}/subproducto",
    operation_id="CTACambioSubproducto",
    status_code=202,
    openapi_extra={"x-roles": list(cambio_subproducto.ROLES)},
)
def solicitar_cambio_subproducto(
    idCuenta: IdRecurso,
    datos: cambio_subproducto.Destino,
    request: Request,
    usuario: AsesorCambio,
    actor: aprobaciones.Actual,
    cola: aprobaciones.Cola,
) -> SolicitudAceptada:
    cambio = cambio_subproducto.CambioAprobable(
        id_sub_producto=datos.id_sub_producto,
        realizado_por=actor.id_interno,
    )
    id_solicitud = cola.solicitar(
        actor,
        cambio_subproducto.CODIGO,
        _objetivo_cambio(idCuenta, usuario),
        cambio.model_dump(mode="json"),
        hoy(),
        aprobaciones.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)


router.include_router(_gestion_router, prefix="/cuentas")
router.include_router(_cambio_router, prefix="/cuentas")
