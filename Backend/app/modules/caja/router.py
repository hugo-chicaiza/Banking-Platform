"""CAJ-01..CAJ-18 · Caja: jornadas, dotaciones, ventanilla, cuadre y cierre.

El router exige sesión mediante require_auth y cada endpoint valida sus roles.
Las operaciones de escritura quedan sujetas al control CSRF de usuario_actual.
Las operaciones que necesitan un identificador interno deben fallar cerradas
si el usuario de WorkOS todavía no está vinculado.
"""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import Connection

from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    problema,
    solo_parametros,
)
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa, seguridad
from app.core.security.auth import (
    Usuario,
    UsuarioActual,
    require_auth,
    require_permiso,
    require_roles,
)
from app.core.security.operador import IdInterno, exigir_id_interno
from app.modules.aprobaciones import lecturas as lecturas_aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada, SolicitudDetalle
from app.modules.aprobaciones.router import (
    Actual,
    Cola,
    alcance_operativo,
    contexto,
)
from app.modules.aprobaciones.router import Id as IdSolicitudAprobacion
from app.modules.auth.agencias import exigir_matriz
from app.modules.caja import (
    aportes,
    aprobacion_monetaria,
    dotaciones,
    estado_caja,
    ficha,
    fin_de_dia,
    limite_efectivo,
    redenciones,
    service,
    transferencias,
)
from app.modules.caja.schemas import (
    INT32_MAX,
    AporteVentanilla,
    AutorizacionCuadre,
    AutorizadorDotacion,
    BorradorConteo,
    CajaFisica,
    CajaFisicaCrear,
    CertificadosVentanilla,
    Comprobante,
    ConsultaCuentaDestino,
    ConteoFisico,
    CuadreCaja,
    CuadreCajaCreate,
    CuentaDestino,
    DepositoVentanilla,
    Devolucion,
    DevolucionRequest,
    Dotacion,
    Entrada,
    FinDeDia,
    Jornada,
    JornadaActual,
    JornadaOpen,
    PageJornada,
    PageMovimientoCaja,
    PrevalidacionVentanilla,
    RechazarDotacion,
    ResultadoPrevalidacion,
    RetiroVentanilla,
    ReversoRequest,
    SeriesBilletesRequest,
    SolicitarDotacion,
    SolicitudDevolucion,
    SolicitudDotacion,
    TipoPropioVentanilla,
    TransferenciaVentanilla,
)
from app.modules.creditos.pagos_api import (
    CancelacionEfectivo,
    DatosPagoEfectivo,
    PagoEfectivoResponse,
    cobrar_en_efectivo,
)
from app.modules.parametros.funciones import funcion_pendiente
from app.modules.parametros.service import hoy
from app.modules.seguridad import funciones
from app.modules.transacciones import tipos_propios
from app.modules.transacciones.contabilidad_ventanilla import (
    dependencias_aporte,
    dependencias_deposito,
    dependencias_pago_redencion,
    dependencias_retiro,
)
from app.modules.transacciones.dependencias import DependenciasOperacion
from app.modules.transacciones.inusuales import OperacionPendiente


def _sin_cache(response: Response) -> None:
    """Evita almacenar información de caja en cachés."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"


router = APIRouter(
    prefix="/caja",
    tags=["Caja"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_auth),
        Depends(_sin_cache),
    ],
)

Conexion = Annotated[Connection, Depends(cooperativa)]


@router.post(
    "/ficha-socio/consulta",
    operation_id="CAJFichaConsultar",
    response_model=ficha.FichaSocio,
    dependencies=[Depends(require_roles("CAJERO")), Depends(solo_parametros())],
)
def ficha_consultar(
    datos: ficha.BuscarSocio,
    request: Request,
    conn: Conexion,
    usuario: UsuarioActual,
    id_interno: IdInterno,
):
    """Abre una atencion por cedula o numeroCuenta. Alertas de debito orientativas. Descartar la ficha al cerrar o salir."""
    return ficha.consultar(
        conn, usuario, exigir_id_interno(id_interno), ip_cliente(request.scope), datos
    )


@router.post(
    "/ficha-socio/finalizar",
    operation_id="CAJFichaFinalizar",
    response_model=ficha.DuracionAtencion,
    dependencies=[Depends(require_roles("CAJERO")), Depends(solo_parametros())],
)
def ficha_finalizar(
    datos: ficha.Atencion,
    request: Request,
    conn: Conexion,
    usuario: UsuarioActual,
    id_interno: IdInterno,
):
    """Cierra la atencion de esta sesion. Repetir devuelve la misma duracion."""
    return ficha.finalizar(
        conn, usuario, exigir_id_interno(id_interno), ip_cliente(request.scope), datos
    )


@router.post(
    "/ficha-socio/revelacion/desafio",
    operation_id="CAJFichaDesafio",
    response_model=ficha.DesafioRevelacion,
    dependencies=[Depends(require_roles("CAJERO")), Depends(solo_parametros())],
)
def ficha_desafio(
    datos: ficha.CampoFicha,
    request: Request,
    conn: Conexion,
    usuario: UsuarioActual,
    id_interno: IdInterno,
):
    """Solicita MFA para un solo identificador con permiso de datos sensibles."""
    return ficha.identificador(
        conn, usuario, exigir_id_interno(id_interno), ip_cliente(request.scope), datos
    )


@router.post(
    "/ficha-socio/revelacion",
    operation_id="CAJFichaRevelar",
    response_model=ficha.ValorFicha,
    dependencies=[Depends(require_roles("CAJERO")), Depends(solo_parametros())],
)
def ficha_revelar(
    datos: ficha.RevelarFicha,
    request: Request,
    conn: Conexion,
    usuario: UsuarioActual,
    id_interno: IdInterno,
):
    """Revela solo el campo solicitado tras validar MFA. Descartar al cerrar."""
    return ficha.identificador(
        conn, usuario, exigir_id_interno(id_interno), ip_cliente(request.scope), datos
    )


@router.post(
    "/cuentas-destino/consulta",
    response_model=CuentaDestino,
    operation_id="CAJTransferenciaConsultarDestino",
    dependencies=[
        Depends(require_roles("CAJERO")),
        Depends(require_permiso("caj-transferir")),
        Depends(solo_parametros()),
    ],
)
def consultar_cuenta_destino(
    datos: ConsultaCuentaDestino,
    conn: Conexion,
    id_interno: IdInterno,
) -> CuentaDestino:
    exigir_id_interno(id_interno)
    return transferencias.consultar_destino(
        conn, datos.numero_cuenta_destino.get_secret_value()
    )


CodigoAgencia = Annotated[
    str | None,
    Query(
        alias="idAgencia",
        min_length=3,
        max_length=3,
        pattern=r"^\d{3}$",
    ),
]


# ---------------------------------------------------------------------
# CAJ-01: GET /api/v1/caja/cajas-fisicas
# Roles: CAJERO, SUPERVISOR, ADMIN
# ---------------------------------------------------------------------


@router.get(
    "/cajas-fisicas",
    response_model=list[CajaFisica],
    operation_id="CAJ01",
)
def listar_cajas_fisicas(
    usuario: Annotated[
        Usuario,
        Depends(require_roles("CAJERO", "SUPERVISOR", "ADMIN")),
    ],
    _parametros: Annotated[
        None,
        Depends(solo_parametros("idAgencia", "activa")),
    ],
    conn: Conexion,
    id_agencia: CodigoAgencia = None,
    activa: bool | None = None,
) -> list[CajaFisica]:
    """Consulta cajas físicas aplicando los permisos de agencia."""

    return service.listar_cajas_fisicas(
        conn,
        usuario,
        id_agencia,
        activa,
    )


def _administrar_cajas(usuario: UsuarioActual, actor: Actual) -> None:
    if "ADMIN" not in usuario.roles or "ADMIN" not in actor.roles:
        raise problema(403, "SIN_PERMISO", "Se requiere el rol ADMIN.")
    exigir_matriz(usuario)
    if "agencias.editar" not in funciones.efectivos(usuario).funciones:
        raise problema(403, "FUNCION_NO_AUTORIZADA", "Se requiere agencias.editar.")


_ADMIN_CAJA = [
    Depends(require_roles("ADMIN")),
    Depends(_administrar_cajas),
    Depends(solo_parametros()),
]
_POLITICA_CAJA = {
    "x-roles": ["ADMIN"],
    "x-funcion": "agencias.editar",
    "x-agencia-operativa": "Matriz",
}


@router.post(
    "/cajas-fisicas",
    status_code=201,
    response_model=CajaFisica,
    operation_id="CAJ01CrearCajaFisica",
    dependencies=_ADMIN_CAJA,
    openapi_extra=_POLITICA_CAJA,
)
def crear_caja_fisica(
    datos: CajaFisicaCrear,
    conn: Conexion,
    actor: Actual,
    usuario: UsuarioActual,
    request: Request,
) -> CajaFisica:
    """Desde Matriz, ADMIN con agencias.editar puede elegir cualquier agencia activa como destino.
    El código es único por agencia (409 CODIGO_CAJA_DUPLICADO). Una caja activa
    requiere un límite aprobado por E0-08 antes de abrir jornada. Se conserva el alcance
    operativo restringido para ADMIN con rol CAJERO o ASESOR."""
    alcance_operativo(actor, usuario, datos.id_agencia)
    return service.crear_caja_fisica(conn, datos, actor, contexto(request, usuario))


IdCajaFisica = Annotated[int, Path(alias="idCajaFisica", gt=0, le=INT32_MAX)]


# Máximo de efectivo de una caja: lo solicita un ADMIN y lo aprueba otra persona (E1-10).
@router.put(
    "/cajas-fisicas/{idCajaFisica}/limite-efectivo",
    status_code=202,
    response_model=SolicitudAceptada,
    operation_id="CAJ01LimiteEfectivo",
    dependencies=_ADMIN_CAJA,
    openapi_extra=_POLITICA_CAJA,
)
def solicitar_limite_efectivo(
    id_caja: IdCajaFisica,
    datos: limite_efectivo.PropuestaLimiteEfectivo,
    conn: Conexion,
    actor: Actual,
    cola: Cola,
    usuario: UsuarioActual,
    request: Request,
) -> SolicitudAceptada:
    """ADMIN con agencias.editar desde Matriz. Requiere otra persona para aprobar en E0-08."""
    objetivo = limite_efectivo.objetivo(conn, id_caja)
    conn.rollback()
    alcance_operativo(actor, usuario, objetivo.agencia)
    id_solicitud = cola.solicitar(
        actor,
        limite_efectivo.OPERACION.codigo,
        objetivo,
        datos.model_dump(mode="json", by_alias=True),
        hoy(),
        contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)


# Activar o desactivar una ventanilla: solo ADMIN, con motivo al desactivar.
@router.patch(
    "/cajas-fisicas/{idCajaFisica}/estado",
    response_model=estado_caja.CajaEstadoResultado,
    operation_id="CAJ01Estado",
    dependencies=_ADMIN_CAJA,
    openapi_extra=_POLITICA_CAJA,
)
def cambiar_estado_caja(
    id_caja: IdCajaFisica,
    datos: estado_caja.CajaEstadoEntrada,
    conn: Conexion,
    actor: Actual,
    usuario: UsuarioActual,
    request: Request,
) -> estado_caja.CajaEstadoResultado:
    """ADMIN con agencias.editar desde Matriz. Indique el motivo para desactivar."""
    return estado_caja.cambiar(
        conn,
        id_caja,
        datos,
        actor,
        contexto(request, usuario),
        lambda agencia: alcance_operativo(actor, usuario, agencia),
    )


# ---------------------------------------------------------------------
# CAJ-02: GET /api/v1/caja/jornadas
# Roles: SUPERVISOR, CONTADOR, AUDITOR, ADMIN
# ---------------------------------------------------------------------


@router.get(
    "/jornadas",
    response_model=PageJornada,
    operation_id="CAJ02",
)
def consultar_jornadas(
    usuario: Annotated[
        Usuario,
        Depends(require_roles("SUPERVISOR", "CONTADOR", "AUDITOR", "ADMIN")),
    ],
    _parametros: Annotated[
        None,
        Depends(
            solo_parametros(
                "idAgencia",
                "idUsuario",
                "estado",
                "desde",
                "hasta",
                "page",
                "pageSize",
                "sort",
            )
        ),
    ],
    conn: Conexion,
    id_agencia: CodigoAgencia = None,
    id_usuario: Annotated[
        int | None,
        Query(alias="idUsuario", ge=1, le=INT32_MAX),
    ] = None,
    estado: Literal["ABIERTA", "CERRADA", "CANCELADA"] | None = None,
    desde: date | None = None,
    hasta: date | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[
        int,
        Query(alias="pageSize", ge=1, le=100),
    ] = 20,
    sort: str = "fechaHoraApertura,desc",
) -> PageJornada:
    """Consulta jornadas con filtros, paginación y aislamiento por agencia."""

    return service.listar_jornadas(
        conn,
        usuario=usuario,
        id_agencia=id_agencia,
        id_usuario=id_usuario,
        estado=estado,
        desde=desde,
        hasta=hasta,
        page=page,
        page_size=page_size,
        sort=sort,
    )


# --- E7-12: fin de día de la agencia ----------


@router.get(
    "/agencias/{idAgencia}/fin-de-dia",
    response_model=FinDeDia,
    operation_id="CAJFinDeDia",
)
def consultar_fin_de_dia(
    usuario: Annotated[
        Usuario,
        Depends(require_roles("SUPERVISOR", "CONTADOR", "AUDITOR")),
    ],
    _parametros: Annotated[None, Depends(solo_parametros("fecha"))],
    conn: Conexion,
    id_agencia: Annotated[str, Path(alias="idAgencia", pattern=r"^\d{3}$")],
    fecha: date | None = None,
) -> FinDeDia:
    """Qué falta en la agencia antes del cierre diario. Por defecto, el día vigente."""
    return fin_de_dia.consultar(conn, usuario, id_agencia, fecha)


# --- CAJ-04: jornada actual del cajero ----------


# CAJ-04. Roles: CAJERO.
# Ruta literal antes de /jornadas/{idJornada}
@router.get(
    "/jornadas/actual",
    response_model=JornadaActual,
    operation_id="CAJ04",
    dependencies=[Depends(require_roles("CAJERO"))],
)
def jornada_actual(
    usuario: UsuarioActual,
    _parametros: Annotated[None, Depends(solo_parametros())],
    id_interno: IdInterno,
    conn: Conexion,
) -> JornadaActual:
    del usuario
    return service.jornada_actual(conn, id_interno)


# --- CAJ-05: detalle de jornada ---

IdJornada = Annotated[int, Path(alias="idJornada", gt=0, le=INT32_MAX)]


@router.get(
    "/jornadas/{idJornada}",
    response_model=Jornada,
    operation_id="CAJ05",
    dependencies=[Depends(require_roles("CAJERO", "SUPERVISOR", "CONTADOR"))],
)
def obtener_jornada(
    usuario: UsuarioActual,
    _parametros: Annotated[None, Depends(solo_parametros())],
    id_interno: IdInterno,
    id_jornada: IdJornada,
    conn: Conexion,
) -> Jornada:
    """Consulta el detalle de una jornada autorizada."""
    return service.obtener_jornada(conn, usuario, id_interno, id_jornada)


# --- CAJ-08: dotaciones de la jornada ----------


@router.get(
    "/jornadas/{idJornada}/dotaciones",
    response_model=list[Dotacion],
    operation_id="CAJ08",
    dependencies=[Depends(require_roles("CAJERO", "SUPERVISOR", "CONTADOR"))],
)
def listar_dotaciones(
    usuario: UsuarioActual,
    _parametros: Annotated[None, Depends(solo_parametros())],
    id_interno: IdInterno,
    id_jornada: IdJornada,
    conn: Conexion,
) -> list[Dotacion]:
    return service.listar_dotaciones(conn, usuario, id_interno, id_jornada)


# --- CAJ-12: movimientos de caja ----------


Pagina = Annotated[int, Query(ge=1, le=1_000_000)]

TamanoPagina = Annotated[int, Query(alias="pageSize", ge=1, le=100)]

Orden = Annotated[str | None, Query(max_length=40)]


@router.get(
    "/jornadas/{idJornada}/movimientos",
    response_model=PageMovimientoCaja,
    operation_id="CAJ12",
    dependencies=[Depends(require_roles("CAJERO", "SUPERVISOR", "CONTADOR"))],
)
def listar_movimientos(
    usuario: UsuarioActual,
    _parametros: Annotated[
        None,
        Depends(solo_parametros("page", "pageSize", "sort")),
    ],
    id_interno: IdInterno,
    id_jornada: IdJornada,
    conn: Conexion,
    page: Pagina = 1,
    page_size: TamanoPagina = 20,
    sort: Orden = None,
) -> PageMovimientoCaja:
    return service.listar_movimientos(
        conn,
        usuario,
        id_interno,
        id_jornada,
        page,
        page_size,
        sort,
    )


# --- CAJ-14: consultar cuadre ----------


@router.get(
    "/jornadas/{idJornada}/cuadre",
    response_model=CuadreCaja,
    operation_id="CAJ14",
    dependencies=[Depends(require_roles("CAJERO", "SUPERVISOR", "CONTADOR", "ADMIN"))],
)
def obtener_cuadre(
    usuario: UsuarioActual,
    _parametros: Annotated[None, Depends(solo_parametros())],
    id_interno: IdInterno,
    id_jornada: IdJornada,
    conn: Conexion,
) -> CuadreCaja:
    return service.obtener_cuadre(conn, usuario, id_interno, id_jornada)


# --- CAJ-06: cancelación de jornada ----------


@router.post(
    "/jornadas/{idJornada}/cancelacion",
    response_model=Jornada,
    operation_id="CAJ06",
    dependencies=[Depends(require_roles("SUPERVISOR"))],
)
def cancelar_jornada(
    request: Request,
    usuario: UsuarioActual,
    id_jornada: IdJornada,
    datos: ReversoRequest,
    conn: Conexion,
) -> Jornada:
    """Cancela una jornada abierta y sin actividad."""
    return service.cancelar_jornada(
        conn,
        usuario,
        id_jornada,
        datos.motivo,
        ip_cliente(request.scope),
    )


# --- CAJ-03: apertura de jornada ----------


@router.post(
    "/jornadas",
    response_model=Jornada,
    status_code=201,
    operation_id="CAJ03",
    dependencies=[
        Depends(require_roles("CAJERO")),
    ],
)
def abrir_jornada(
    request: Request,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    datos: JornadaOpen,
    conn: Conexion,
    conn_seguridad: Annotated[Connection, Depends(seguridad)],
) -> Jornada:
    """Abre una jornada para el cajero autenticado. Las cajas nuevas requieren un límite aprobado
    (409 LIMITE_CAJA_PENDIENTE). El límite debe cubrir el mínimo vigente y el dinero inicial
    (409 LIMITE_CAJA_INSUFICIENTE o LIMITE_CAJA_EXCEDIDO)."""
    return service.abrir_jornada(
        conn,
        conn_seguridad,
        usuario,
        id_interno,
        datos,
        ip_cliente(request.scope),
    )


# --- CAJ-07: dotación ----------


@router.post(
    "/jornadas/{idJornada}/dotaciones",
    operation_id="CAJ07",
    deprecated=True,
    status_code=410,
    response_model=None,
    responses={
        410: {
            **RESPUESTAS_ERROR[409],
            "description": "Crear una solicitud de dotación y obtener confirmación independiente.",
        }
    },
    dependencies=[Depends(require_roles("CAJERO", "SUPERVISOR"))],
)
def dotacion_directa_retirada(id_jornada: IdJornada) -> None:
    raise problema(
        410,
        "SOLICITUD_DOTACION_REQUERIDA",
        f"Solicite en /api/v1/caja/jornadas/{id_jornada}/solicitudes-dotacion y espere confirmación.",
    )


IdSolicitudDotacion = Annotated[
    int, Path(alias="idSolicitud", gt=0, le=9_223_372_036_854_775_807)
]
ClaveDotacion = Annotated[
    str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,64}$")
]


@router.get(
    "/jornadas/{idJornada}/autorizadores-dotacion",
    response_model=list[AutorizadorDotacion],
    operation_id="CAJ07Autorizadores",
    dependencies=[Depends(require_roles("CAJERO"))],
)
def consultar_autorizadores_dotacion(
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    conn: Conexion,
) -> list[AutorizadorDotacion]:
    return dotaciones.consultar_autorizadores(
        conn, usuario, exigir_id_interno(id_interno), id_jornada
    )


@router.post(
    "/jornadas/{idJornada}/solicitudes-dotacion",
    status_code=202,
    response_model=SolicitudDotacion,
    operation_id="CAJ07Solicitud",
    dependencies=[Depends(require_roles("CAJERO"))],
)
def solicitar_dotacion(
    request: Request,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    datos: SolicitarDotacion,
    conn: Conexion,
    clave: ClaveDotacion,
) -> SolicitudDotacion:
    return dotaciones.solicitar(
        conn,
        usuario,
        exigir_id_interno(id_interno),
        id_jornada,
        datos,
        clave,
        ip_cliente(request.scope),
    )


@router.get(
    "/jornadas/{idJornada}/solicitudes-dotacion",
    response_model=list[SolicitudDotacion],
    operation_id="CAJ07Solicitudes",
    dependencies=[Depends(require_roles("CAJERO", "SUPERVISOR", "ADMIN"))],
)
def consultar_solicitudes_dotacion(
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    conn: Conexion,
    antes_de: Annotated[
        int | None, Query(alias="antesDe", gt=0, le=9_223_372_036_854_775_807)
    ] = None,
) -> list[SolicitudDotacion]:
    return dotaciones.consultar(
        conn, usuario, exigir_id_interno(id_interno), id_jornada, antes_de
    )


@router.post(
    "/solicitudes-dotacion/{idSolicitud}/confirmacion",
    status_code=201,
    response_model=Dotacion,
    responses={200: {"model": Dotacion, "description": "Confirmación ya aplicada"}},
    operation_id="CAJ07Confirmacion",
    dependencies=[Depends(require_roles("SUPERVISOR", "ADMIN"))],
)
def confirmar_dotacion(
    request: Request,
    response: Response,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_solicitud: IdSolicitudDotacion,
    conn: Conexion,
    datos: Entrada | None = None,
) -> Dotacion:
    resultado, repetida = dotaciones.confirmar(
        conn,
        usuario,
        exigir_id_interno(id_interno),
        id_solicitud,
        ip_cliente(request.scope),
    )
    if repetida:
        response.status_code = 200
    return resultado


@router.post(
    "/solicitudes-dotacion/{idSolicitud}/rechazo",
    response_model=SolicitudDotacion,
    operation_id="CAJ07Rechazo",
    dependencies=[Depends(require_roles("SUPERVISOR", "ADMIN"))],
)
def rechazar_dotacion(
    request: Request,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_solicitud: IdSolicitudDotacion,
    datos: RechazarDotacion,
    conn: Conexion,
) -> SolicitudDotacion:
    return dotaciones.rechazar(
        conn,
        usuario,
        exigir_id_interno(id_interno),
        id_solicitud,
        datos.motivo,
        ip_cliente(request.scope),
    )


# --- CAJ-13: generar cuadre ----------


@router.post(
    "/jornadas/{idJornada}/cuadre",
    response_model=CuadreCaja,
    status_code=201,
    operation_id="CAJ13",
    dependencies=[Depends(require_roles("CAJERO"))],
)
def generar_cuadre(
    request: Request,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    datos: CuadreCajaCreate,
    conn: Conexion,
) -> CuadreCaja:
    """Genera un cuadre con totales calculados y estado PENDIENTE."""
    return service.generar_cuadre(
        conn,
        usuario,
        id_interno,
        id_jornada,
        datos,
        ip_cliente(request.scope),
    )


# --- CAJ-16: conteo físico ----------


@router.put(
    "/jornadas/{idJornada}/cuadre/conteo",
    response_model=CuadreCaja,
    operation_id="CAJ16",
    dependencies=[Depends(require_roles("CAJERO"))],
)
def registrar_conteo(
    request: Request,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    datos: ConteoFisico,
    conn: Conexion,
) -> CuadreCaja:
    """Registra el conteo físico y recalcula la diferencia."""
    return service.registrar_conteo(
        conn,
        usuario,
        id_interno,
        id_jornada,
        datos,
        ip_cliente(request.scope),
    )


@router.get(
    "/jornadas/{idJornada}/cuadre/conteo/borrador",
    operation_id="CAJ16ConsultarBorrador",
    response_model=BorradorConteo | None,
    dependencies=[Depends(require_roles("CAJERO"))],
)
def obtener_borrador_conteo(
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    conn: Conexion,
) -> BorradorConteo | None:
    """Recupera el conteo en progreso de la jornada."""
    return service.borrador_conteo(conn, usuario, id_interno, id_jornada)


@router.put(
    "/jornadas/{idJornada}/cuadre/conteo/borrador",
    operation_id="CAJ16GuardarBorrador",
    response_model=BorradorConteo,
    dependencies=[Depends(require_roles("CAJERO"))],
)
def guardar_borrador_conteo(
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    datos: BorradorConteo,
    conn: Conexion,
) -> BorradorConteo | None:
    """Guarda el desglose acumulado, sin finalizar el conteo."""
    return service.borrador_conteo(conn, usuario, id_interno, id_jornada, datos)


# --- CAJ-15: devolución a bóveda ----------


@router.post(
    "/jornadas/{idJornada}/solicitudes-devolucion",
    operation_id="CAJ15Solicitud",
    response_model=SolicitudDevolucion,
    status_code=201,
    dependencies=[Depends(require_roles("CAJERO"))],
)
def solicitar_devolucion(
    request: Request,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    datos: DevolucionRequest,
    clave: ClaveDotacion,
    conn: Conexion,
) -> SolicitudDevolucion:
    """El cajero registra la entrega y asigna al custodio de bóveda."""
    return service.solicitar_devolucion(
        conn, usuario, id_interno, id_jornada, datos, clave, ip_cliente(request.scope)
    )


@router.get(
    "/jornadas/{idJornada}/solicitudes-devolucion",
    operation_id="CAJ15Solicitudes",
    response_model=list[SolicitudDevolucion],
    dependencies=[Depends(require_roles("CAJERO", "SUPERVISOR", "ADMIN"))],
)
def consultar_solicitudes_devolucion(
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    conn: Conexion,
) -> list[SolicitudDevolucion]:
    """Solicitudes pendientes del cajero o del custodio (supervisor o administrador) autenticado."""
    return service.consultar_solicitudes_devolucion(
        conn, usuario, id_interno, id_jornada
    )


@router.post(
    "/jornadas/{idJornada}/solicitudes-devolucion/cancelacion",
    operation_id="CAJ15CancelarSolicitud",
    status_code=204,
    dependencies=[Depends(require_roles("CAJERO"))],
)
def cancelar_solicitud_devolucion(
    request: Request,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    clave: ClaveDotacion,
    conn: Conexion,
) -> Response:
    service.cancelar_solicitud_devolucion(
        conn, usuario, id_interno, id_jornada, clave, ip_cliente(request.scope)
    )
    return Response(status_code=204)


@router.post(
    "/jornadas/{idJornada}/devoluciones",
    response_model=Devolucion,
    status_code=201,
    operation_id="CAJ15",
    dependencies=[Depends(require_roles("SUPERVISOR", "ADMIN"))],
)
def registrar_devolucion(
    request: Request,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    datos: DevolucionRequest,
    conn: Conexion,
    clave: ClaveDotacion,
) -> Devolucion:
    """Confirma una devolución solicitada por el cajero con la misma clave y el mismo desglose.

    Omita idCuadreCaja en una devolución parcial.
    """
    return service.registrar_devolucion(
        conn,
        usuario,
        id_interno,
        id_jornada,
        datos,
        ip_cliente(request.scope),
        clave,
    )


# --- CAJ-17: autorización del cuadre ----------


# CAJ-17. Roles: SUPERVISOR, ADMIN
@router.post(
    "/jornadas/{idJornada}/cuadre/autorizacion",
    response_model=CuadreCaja,
    operation_id="CAJ17",
    dependencies=[Depends(require_roles("SUPERVISOR", "ADMIN"))],
)
def autorizar_cuadre(
    request: Request,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    datos: AutorizacionCuadre,
    conn: Conexion,
) -> CuadreCaja:
    return service.autorizar_cuadre(
        conn,
        usuario,
        id_interno,
        id_jornada,
        datos,
        ip_cliente(request.scope),
    )


# --- CAJ-18: cierre de jornada ----------


# CAJ-18. Rol: CAJERO
@router.post(
    "/jornadas/{idJornada}/cierre",
    response_model=Jornada,
    operation_id="CAJ18",
    dependencies=[Depends(require_roles("CAJERO"))],
)
def cerrar_jornada(
    request: Request,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    conn: Conexion,
) -> Jornada:
    """Cierra con conteo vigente, diferencia autorizada y efectivo contado devuelto."""
    return service.cerrar_jornada(
        conn,
        usuario,
        id_interno,
        id_jornada,
        ip_cliente(request.scope),
    )


# --- CAJ-09: depósito en ventanilla ----------


def _operacion_ventanilla(
    request: Request,
    response: Response,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    datos: DepositoVentanilla | RetiroVentanilla,
    conn: Connection,
    deps: DependenciasOperacion,
    tipo: service.TipoVentanilla,
    clase: type[service.AdaptadorVentanilla] | None = None,
) -> Comprobante | JSONResponse:
    """Envío común de depósito, retiro y aporte: 201, 202 si queda pendiente de
    aprobación monetaria y 200 con Idempotent-Replay si es una repetición."""
    try:
        with funcion_pendiente(service.FUNCION_VENTANILLA[tipo], conn, usuario):
            comprobante, repeticion = service.operacion_ventanilla(
                conn,
                usuario,
                id_interno,
                id_jornada,
                datos,
                ip_cliente(request.scope),
                deps,
                tipo,
                clase=clase,
            )
    except aprobacion_monetaria.Pendiente as pendiente:
        return JSONResponse(
            status_code=202,
            content=pendiente.respuesta.model_dump(mode="json", by_alias=True),
        )
    if repeticion:
        response.status_code = 200
        response.headers["Idempotent-Replay"] = "true"
    return comprobante


@router.post(
    "/jornadas/{idJornada}/depositos",
    response_model=Comprobante,
    status_code=201,
    operation_id="CAJ09",
    responses={
        202: {"model": SolicitudAceptada},
        200: {"model": Comprobante, "description": "Repetición idempotente"},
    },
    dependencies=[Depends(require_roles("CAJERO"))],
)
def registrar_deposito(
    request: Request,
    response: Response,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    datos: DepositoVentanilla,
    conn: Conexion,
    deps: Annotated[
        DependenciasOperacion,
        Depends(dependencias_deposito),
    ],
) -> Comprobante | JSONResponse:
    """Registra un depósito idempotente."""
    return _operacion_ventanilla(
        request,
        response,
        usuario,
        id_interno,
        id_jornada,
        datos,
        conn,
        deps,
        "Deposito",
    )


@router.post(
    "/jornadas/{idJornada}/aportes",
    response_model=Comprobante,
    status_code=201,
    operation_id="CAJAporteCertificado",
    responses={
        202: {"model": SolicitudAceptada},
        200: {"model": Comprobante, "description": "Repetición idempotente"},
    },
    dependencies=[Depends(require_roles("CAJERO"))],
)
def registrar_aporte(
    request: Request,
    response: Response,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    datos: AporteVentanilla,
    conn: Conexion,
    deps: Annotated[DependenciasOperacion, Depends(dependencias_aporte)],
) -> Comprobante | JSONResponse:
    """E7-10: aporte en efectivo a la cuenta de certificados (tope y activación E6-09)."""
    return _operacion_ventanilla(
        request,
        response,
        usuario,
        id_interno,
        id_jornada,
        datos,
        conn,
        deps,
        aportes.TIPO,
        aportes.AdaptadorAporte,
    )


@router.get(
    "/cuentas/{idCuenta}/certificados",
    response_model=CertificadosVentanilla,
    operation_id="CAJCertificadosConsulta",
    dependencies=[Depends(require_roles("CAJERO")), Depends(solo_parametros())],
)
def consultar_certificados(
    response: Response,
    usuario: UsuarioActual,
    id_cuenta: Annotated[int, Path(alias="idCuenta", gt=0, le=INT32_MAX)],
    conn: Conexion,
) -> CertificadosVentanilla:
    """E7-10: tope disponible del aporte y redención aprobada por pagar en efectivo."""
    response.headers["Cache-Control"] = "no-store"
    return aportes.certificados_ventanilla(conn, usuario, id_cuenta)


@router.get(
    "/cuentas/{idCuenta}/tipos-propios",
    response_model=list[TipoPropioVentanilla],
    operation_id="CAJTiposPropios",
    dependencies=[Depends(require_roles("CAJERO")), Depends(solo_parametros())],
)
def consultar_tipos_propios(
    response: Response,
    id_cuenta: Annotated[int, Path(alias="idCuenta", gt=0, le=INT32_MAX)],
    conn: Conexion,
) -> list[dict[str, str]]:
    """PAR-I04: tipos de transacción propios que esta cuenta admite en ventanilla.

    Una cuenta que no existe o es de otra entidad no tiene ninguno.
    """
    response.headers["Cache-Control"] = "no-store"
    return tipos_propios.utilizables(
        conn, id_cuenta, service.AdaptadorVentanilla.codigo_canal
    )


class PagoCuotaVentanilla(DatosPagoEfectivo):
    id_credito: Annotated[int, Field(gt=0, le=9223372036854775807)]


@router.post(
    "/jornadas/{idJornada}/pagos-credito",
    status_code=201,
    operation_id="CAJPagoCuotaCredito",
    dependencies=[
        Depends(require_roles("CAJERO")),
        Depends(require_permiso("cre-pago")),
        Depends(require_permiso("caj-deposito")),
    ],
)
def cobrar_cuota_credito(
    id_jornada: IdJornada,
    datos: PagoCuotaVentanilla,
    conn: Conexion,
    usuario: UsuarioActual,
    request: Request,
    response: Response,
    clave: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=30)],
    deps: Annotated[DependenciasOperacion, Depends(dependencias_deposito)],
) -> PagoEfectivoResponse:
    return cobrar_en_efectivo(
        datos.id_credito,
        CancelacionEfectivo(
            id_jornada=id_jornada, **datos.model_dump(exclude={"id_credito"})
        ),
        conn,
        usuario,
        request,
        response,
        clave,
        deps,
        cancelacion=False,
    )


@router.get(
    "/solicitudes/{idSolicitud}",
    response_model=SolicitudDetalle,
    operation_id="CAJSolicitudMonetaria",
)
def consultar_solicitud_monetaria(
    id_solicitud: IdSolicitudAprobacion,
    actor: Actual,
    cola: Cola,
    usuario: UsuarioActual,
) -> SolicitudDetalle:
    datos = lecturas_aprobaciones.detalle(cola, actor, id_solicitud)
    if datos.codigo_transaccion != aprobacion_monetaria.CODIGO:
        raise problema(
            404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no esta disponible."
        )
    alcance_operativo(actor, usuario, datos.id_agencia)
    return datos


# --- CAJ-10: series de billetes ----------


@router.post(
    "/jornadas/{idJornada}/operaciones/prevalidacion",
    response_model=ResultadoPrevalidacion,
    operation_id="CAJ09Prevalidacion",
    dependencies=[Depends(require_roles("CAJERO"))],
)
def prevalidar_operacion(
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    datos: PrevalidacionVentanilla,
    conn: Conexion,
    deposito: Annotated[DependenciasOperacion, Depends(dependencias_deposito)],
    retiro: Annotated[DependenciasOperacion, Depends(dependencias_retiro)],
    aporte: Annotated[DependenciasOperacion, Depends(dependencias_aporte)],
) -> ResultadoPrevalidacion:
    """Comisión, exoneración, autorización, activación y series previstas, sin
    registrar nada.

    Aplica las mismas validaciones que el envío (depósito, retiro o aporte E7-10): no
    numera, no mueve saldo ni efectivo, no activa la cuenta, no registra rechazos y no
    crea solicitudes de aprobación.
    """
    deps, clase = {
        "Deposito": (deposito, None),
        "Retiro": (retiro, None),
        "Aporte_Certificado": (aporte, aportes.AdaptadorAporte),
    }[datos.tipo]
    with funcion_pendiente(service.FUNCION_VENTANILLA[datos.tipo], conn, usuario):
        previsto = service.prevalidar_ventanilla(
            conn,
            usuario,
            id_interno,
            id_jornada,
            datos.como_operacion(),
            deps,
            datos.tipo,
            clase,
        )
    return ResultadoPrevalidacion(
        tipo=datos.tipo,
        monto=datos.monto,
        comision=previsto.comision,
        total=previsto.total,
        requiere_autorizacion=previsto.requiere_autorizacion,
        activa_cuenta=previsto.activa_cuenta,
        saldo_disponible=previsto.disponible,
        denominaciones_con_serie=previsto.denominaciones_con_serie,
    )


@router.post(
    "/depositos/{idTransaccion}/series",
    status_code=204,
    response_class=Response,
    operation_id="CAJ10",
    dependencies=[Depends(require_roles("CAJERO"))],
)
def registrar_series(
    request: Request,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_transaccion: Annotated[
        int,
        Path(
            alias="idTransaccion",
            gt=0,
            le=9_223_372_036_854_775_807,
        ),
    ],
    datos: SeriesBilletesRequest,
    conn: Conexion,
) -> None:
    """Registra las series de billetes de un depósito."""
    service.registrar_series(
        conn,
        usuario,
        id_interno,
        id_transaccion,
        datos,
        ip_cliente(request.scope),
    )


# --- CAJ-11: retiro en ventanilla ----------


# CAJ-11. Roles: CAJERO
_ERROR_422 = RESPUESTAS_ERROR[422]["content"]["application/problem+json"]["schema"]


@router.post(
    "/jornadas/{idJornada}/retiros",
    response_model=Comprobante,
    status_code=201,
    operation_id="CAJ11",
    responses={
        202: {"model": SolicitudAceptada},
        422: {
            "description": RESPUESTAS_ERROR[422]["description"],
            "content": {
                "application/problem+json": {
                    "schema": {
                        **_ERROR_422,
                        "properties": {
                            **_ERROR_422["properties"],
                            "montoRequerido": {
                                "type": "string",
                                "pattern": r"^\d+\.\d{2}$",
                                "description": "Monto del retiro más la comisión cuando faltan fondos.",
                                "example": "50.45",
                            },
                        },
                    }
                }
            },
        },
    },
    dependencies=[Depends(require_roles("CAJERO"))],
)
def registrar_retiro(
    request: Request,
    response: Response,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    datos: RetiroVentanilla,
    conn: Conexion,
    deps: Annotated[
        DependenciasOperacion,
        Depends(dependencias_retiro),
    ],
    deps_redencion: Annotated[
        DependenciasOperacion,
        Depends(dependencias_pago_redencion),
    ],
) -> Comprobante | JSONResponse:
    """Autoriza el retiro y valida el efectivo de la caja.

    Con `idRedencion` paga en efectivo la redención aprobada de la cuenta de
    certificados (E7-10, bandera FUNCION_CAJA_PAGO_REDENCION).
    La operación es idempotente por registroUnico.
    """
    if datos.id_redencion is not None:
        return _operacion_ventanilla(
            request,
            response,
            usuario,
            id_interno,
            id_jornada,
            datos,
            conn,
            deps_redencion,
            redenciones.TIPO,
            redenciones.AdaptadorPagoRedencion,
        )
    # La bandera FUNCION_CAJA_RETIRO la verifica el adaptador dentro de la transacción.
    return _operacion_ventanilla(
        request, response, usuario, id_interno, id_jornada, datos, conn, deps, "Retiro"
    )


@router.post(
    "/jornadas/{idJornada}/transferencias",
    response_model=Comprobante,
    status_code=201,
    operation_id="CAJTransferenciaInterna",
    responses={
        200: {"model": Comprobante, "description": "Repetición idempotente"},
        202: {
            "model": SolicitudAceptada | OperacionPendiente,
            "description": "Pendiente de segunda aprobación o de que el cliente la confirme",
        },
    },
    dependencies=[
        Depends(require_roles("CAJERO")),
        Depends(require_permiso("caj-transferir")),
        Depends(solo_parametros()),
    ],
)
def registrar_transferencia(
    request: Request,
    response: Response,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    id_jornada: IdJornada,
    datos: TransferenciaVentanilla,
    conn: Conexion,
    deps: Annotated[DependenciasOperacion, Depends(dependencias_retiro)],
) -> Comprobante | JSONResponse:
    try:
        resultado, repeticion = transferencias.transferir(
            conn,
            usuario,
            id_interno,
            id_jornada,
            datos,
            ip_cliente(request.scope),
            deps,
        )
    except aprobacion_monetaria.Pendiente as pendiente:
        return JSONResponse(
            status_code=202,
            content=pendiente.respuesta.model_dump(mode="json", by_alias=True),
        )
    if isinstance(resultado, OperacionPendiente):
        return JSONResponse(
            status_code=202,
            content=resultado.model_dump(mode="json", by_alias=True),
            headers={"Idempotent-Replay": "true"} if repeticion else None,
        )
    if repeticion:
        response.status_code = 200
        response.headers["Idempotent-Replay"] = "true"
    return resultado
