"""E8-01 · Consultar la bitácora de auditoría (#412) · E8-02 · Verificar su integridad (#413).

Lectura: ADMIN, SUPERVISOR y AUDITOR (el historial dentro de una ficha, solo ADMIN y
SUPERVISOR); exportación: ADMIN y AUDITOR con el permiso de
exportar. El 403 queda registrado por AccesoDenegadoMiddleware (ASVS 16.3.2) y cada
lectura exitosa como AUD_LECTURA. Los filtros van en el cuerpo, nunca en la URL.
"""

import time
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy import Connection

from app.core import csv as csv_tool
from app.core import pdf as pdf_tool
from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.trazas import trazar
from app.core.database.db import cooperativa, get_engine, seguridad
from app.core.security import audit
from app.core.security.auth import Usuario, require_auth, require_roles
from app.core.security.operador import exigir_id_interno
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.router import Actual, Cola, contexto
from app.modules.auditoria import alertas, integridad, service
from app.modules.auditoria.schemas import (
    AlertaDetalle,
    AlertaItem,
    ConsultaOpciones,
    ConsultaUsuarios,
    EstadoAlerta,
    EventoDetalle,
    FiltrosBusqueda,
    FiltrosExportacion,
    OpcionesFiltros,
    PageAlertas,
    PageEventos,
    PageUsuarios,
    PageVerificaciones,
    RangoVerificacion,
    ReglaAlertaEntrada,
    ReglaAlertaItem,
    RevisionAlertaEntrada,
    TipoEvento,
    Verificacion,
)
from app.modules.auth.agencias import exigir_matriz

_LECTURA = ("ADMIN", "SUPERVISOR", "AUDITOR")
# Historial de auditoría dentro de las fichas: solo administración y supervisión
_HISTORIAL = ("ADMIN", "SUPERVISOR")
_EXPORTACION = ("ADMIN", "AUDITOR")
MAX_FILAS_EXPORTACION = 1000


def _sin_cache(response: Response) -> None:
    """ASVS 14.3.2: la bitácora no queda en cachés del navegador ni intermedias."""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/auditoria",
    tags=["auditoria"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_auth),
        # Log con el traceId de cada petición; las lecturas ya dejan AUD_LECTURA
        trazar(
            "AUD",
            "Auditoria.Auditoria",
            consultas=frozenset(
                {
                    "/auditoria/eventos/busqueda",
                    "/auditoria/eventos/opciones",
                    "/auditoria/usuarios/busqueda",
                    "/auditoria/eventos/exportacion",
                }
            ),
        ),
        Depends(exigir_matriz),
        Depends(_sin_cache),
    ],
)
Seg = Annotated[Connection, Depends(seguridad)]
Coop = Annotated[Connection, Depends(cooperativa)]
# El rol se comprueba en `dependencies`, antes de abrir conexiones (403, no 500)
Lector = Annotated[Usuario, Depends(require_auth)]
Exportador = Lector
_ROL_LECTURA = [Depends(require_roles(*_LECTURA))]
_X_LECTURA = {"x-roles": list(_LECTURA)}
_ROL_ADMIN = [Depends(require_roles("ADMIN"))]
_X_ADMIN = {"x-roles": ["ADMIN"]}


_LECTURA_LISTADO_S = 600
_ultima_lectura: dict[tuple[str, str], float] = {}


def _lectura_listado_nueva(usuario: Usuario, recurso: str) -> bool:
    """El listado de alertas se consulta de forma periódica: se deja una constancia por
    usuario y recurso cada 10 minutos. El detalle de una alerta se registra siempre."""
    ahora = time.monotonic()
    clave = (str(usuario.interno()), recurso)
    if ahora - _ultima_lectura.get(clave, -_LECTURA_LISTADO_S) < _LECTURA_LISTADO_S:
        return False
    if len(_ultima_lectura) > 5000:
        _ultima_lectura.clear()
    _ultima_lectura[clave] = ahora
    return True


def _evento(
    usuario: Usuario,
    request: Request,
    accion: str,
    descripcion: str,
    filtros: dict[str, Any],
    id_registro: str | None = None,
) -> audit.EventoAuditoria:
    return audit.EventoAuditoria(
        accion=accion,
        tabla="Auditoria.Auditoria",
        id_registro=id_registro,
        resultado="Exitoso",
        usuario=usuario.interno(),
        ip=ip_cliente(request.scope),
        descripcion=descripcion,
        roles=usuario.roles_texto(),
        agencia=usuario.agencia(),
        sesion=usuario.id_sesion,
        cambios={"filtros": {k: v for k, v in filtros.items() if v is not None}},
    )


@router.post(
    "/eventos/busqueda",
    operation_id="AUDBuscarEventos",
    response_model=PageEventos,
    dependencies=_ROL_LECTURA,
    openapi_extra=_X_LECTURA,
)
def buscar_eventos(
    filtros: FiltrosBusqueda,
    request: Request,
    conn: Seg,
    coop: Coop,
    usuario: Lector,
) -> PageEventos:
    """Eventos por rango de fechas (obligatorio) y filtros, del más reciente al más antiguo."""
    datos = filtros.model_dump()
    pagina = service.buscar(conn, coop, datos, usuario)
    audit.registrar(
        _evento(
            usuario, request, "AUD_LECTURA", f"busqueda filas={pagina.total}", datos
        )
    )
    return pagina


@router.post(
    "/eventos/opciones",
    operation_id="AUDOpcionesFiltros",
    response_model=OpcionesFiltros,
    dependencies=_ROL_LECTURA,
    openapi_extra=_X_LECTURA,
)
def opciones_filtros(
    consulta: ConsultaOpciones,
    request: Request,
    conn: Seg,
    coop: Coop,
    usuario: Lector,
) -> OpcionesFiltros:
    """Agencias, tipos e ids de objetivo, canales y correlaciones presentes en el rango."""
    datos = consulta.model_dump()
    opciones = service.opciones_filtros(conn, coop, datos, usuario)
    audit.registrar(_evento(usuario, request, "AUD_LECTURA", "opciones", datos))
    return opciones


@router.post(
    "/usuarios/busqueda",
    operation_id="AUDBuscarUsuarios",
    response_model=PageUsuarios,
    dependencies=_ROL_LECTURA,
    openapi_extra=_X_LECTURA,
)
def buscar_usuarios(
    consulta: ConsultaUsuarios, request: Request, conn: Seg, usuario: Lector
) -> PageUsuarios:
    """Selector del filtro de usuario. El texto va en el cuerpo (puede ser un documento
    o un correo) y no se registra: la lectura queda solo con su longitud."""
    pagina = service.buscar_usuarios(
        conn, consulta.q, consulta.page, consulta.page_size, usuario
    )
    audit.registrar(
        _evento(
            usuario, request, "AUD_LECTURA", "usuarios", {"longitud": len(consulta.q)}
        )
    )
    return pagina


@router.get(
    "/eventos/{idEvento}",
    operation_id="AUDDetalleEvento",
    response_model=EventoDetalle,
    dependencies=_ROL_LECTURA,
    openapi_extra=_X_LECTURA,
)
def detalle_evento(
    id_evento: Annotated[int, Path(alias="idEvento", ge=1, le=2147483647)],
    request: Request,
    conn: Seg,
    usuario: Lector,
) -> EventoDetalle:
    """Registro, antes y después, aprobación y los demás eventos de la misma petición."""
    evento = service.detalle(conn, id_evento, usuario)
    audit.registrar(
        _evento(
            usuario,
            request,
            "AUD_LECTURA",
            "detalle",
            {"idEvento": id_evento},
            str(id_evento),
        )
    )
    return evento


@router.get(
    "/tipos-evento",
    operation_id="AUDTiposEvento",
    response_model=list[TipoEvento],
    dependencies=_ROL_LECTURA,
    openapi_extra=_X_LECTURA,
)
def tipos_evento(conn: Seg, _usuario: Lector) -> list[TipoEvento]:
    return service.tipos_evento(conn)


@router.get(
    "/objetivos/{tipo}/{id}/eventos",
    operation_id="AUDEventosObjetivo",
    response_model=PageEventos,
    dependencies=[Depends(require_roles(*_HISTORIAL))],
    openapi_extra={"x-roles": list(_HISTORIAL)},
)
def eventos_objetivo(
    tipo: Annotated[str, Path(pattern=r"^[A-Za-z0-9_.]{1,100}$")],
    id_objetivo: Annotated[str, Path(alias="id", pattern=r"^[A-Za-z0-9_.:-]{1,100}$")],
    request: Request,
    conn: Seg,
    usuario: Lector,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 25,
) -> PageEventos:
    """Pestaña Historial: los eventos de un cliente, cuenta, transacción, usuario, etc."""
    pagina = service.eventos_objetivo(conn, tipo, id_objetivo, usuario, page, page_size)
    audit.registrar(
        _evento(
            usuario,
            request,
            "AUD_LECTURA",
            f"objetivo {tipo}",
            {"tipo": tipo, "id": id_objetivo},
            id_objetivo,
        )
    )
    return pagina


_COLUMNAS = (
    "id",
    "fechaHoraLocal",
    "codigoEvento",
    "modulo",
    "severidad",
    "usuario",
    "nombreUsuario",
    "agencia",
    "canal",
    "origen",
    "resultado",
    "tipoObjetivo",
    "idObjetivo",
    "correlacion",
    "descripcion",
    "formatoAnterior",
)


@router.post(
    "/eventos/exportacion",
    operation_id="AUDExportarEventos",
    response_class=Response,
    dependencies=[Depends(require_roles(*_EXPORTACION))],
    responses={
        **RESPUESTAS_ERROR,
        **csv_tool.RESPUESTA_CSV,
        **pdf_tool.respuestas_pdf("Bitácora de auditoría en PDF"),
    },
    openapi_extra={
        "x-roles": list(_EXPORTACION),
        "x-permissions": [csv_tool.PERMISO_EXPORTAR],
    },
)
def exportar_eventos(
    filtros: FiltrosExportacion,
    request: Request,
    conn: Seg,
    coop: Coop,
    usuario: Exportador,
) -> Response:
    """CSV o PDF de la búsqueda, hasta 1000 filas; se registra antes de entregar."""
    csv_tool.autorizar(usuario)
    datos = filtros.model_dump()
    eventos = service.para_exportar(conn, coop, datos, usuario, MAX_FILAS_EXPORTACION)
    filas = [
        (
            e.id,
            e.fecha_hora_local.isoformat() if e.fecha_hora_local else "",
            e.codigo_evento,
            e.modulo,
            e.severidad,
            e.usuario,
            e.nombre_usuario,
            e.agencia,
            e.canal,
            e.origen,
            e.resultado,
            e.tipo_objetivo,
            e.id_objetivo,
            e.correlacion,
            e.descripcion,
            "Sí" if e.formato_anterior else "No",
        )
        for e in eventos
    ]
    if filtros.formato == "csv":
        return csv_tool.responder_csv(
            usuario,
            ip_cliente(request.scope),
            "bitacora-auditoria",
            "Auditoria.Auditoria",
            _COLUMNAS,
            filas,
            evento="AUD_EXPORTACION",
            max_filas=MAX_FILAS_EXPORTACION,
        )
    doc = pdf_tool.DocumentoPdf(
        "Bitácora de auditoría",
        institucion=pdf_tool.institucion_actual(coop),
        generado_por=usuario.nombre,
    )
    doc.campos(
        [
            (clave, str(valor))
            for clave, valor in filtros.model_dump(by_alias=True).items()
            if valor is not None and clave not in ("page", "pageSize")
        ]
    )
    doc.tabla(
        ["Fecha", "Evento", "Usuario", "Agencia", "Resultado", "Objetivo"],
        [
            [
                str(f[1])[:19],
                str(f[2] or ""),
                str(f[6] or f[5] or ""),
                str(f[7] or ""),
                str(f[10] or ""),
                f"{f[11] or ''} {f[12] or ''}".strip(),
            ]
            for f in filas
        ],
    )
    contenido = doc.contenido()
    # ASVS 16.2.5: sin registro no se entrega el archivo
    with get_engine("seguridad").begin() as registro:
        audit.registrar_en_transaccion(
            registro,
            _evento(
                usuario,
                request,
                "AUD_EXPORTACION",
                f"formato=pdf filas={len(filas)}",
                datos,
            ),
        )
    return pdf_tool.respuesta_pdf(contenido, "bitacora-auditoria")


# E8-02 · Integridad de la bitácora
MAX_DIAS_VERIFICACION = 366


@router.post(
    "/verificaciones",
    operation_id="AUDVerificarIntegridad",
    status_code=201,
    response_model=Verificacion,
    dependencies=_ROL_LECTURA,
    openapi_extra=_X_LECTURA,
)
def verificar_integridad(rango: RangoVerificacion, usuario: Lector) -> Verificacion:
    """Recalcula la cadena del rango: `Integra` o `Rota` con la primera secuencia rota (que además
    deja AUD_INTEGRIDAD_ROTA). El resultado queda en Auditoria.VerificacionIntegridad."""
    if rango.desde is None or rango.hasta is None:
        raise problema(
            400, "RANGO_REQUERIDO", "Indique el rango de fechas (desde y hasta)."
        )
    if rango.hasta < rango.desde:
        raise problema(
            422, "RANGO_INVALIDO", "La fecha hasta no puede ser anterior a desde."
        )
    if (rango.hasta - rango.desde).days + 1 > MAX_DIAS_VERIFICACION:
        raise problema(
            422,
            "RANGO_EXCEDIDO",
            f"El rango no puede superar {MAX_DIAS_VERIFICACION} días.",
        )
    resultado = integridad.verificar(
        rango.desde, rango.hasta, exigir_id_interno(usuario.interno())
    )
    if resultado is None:
        raise problema(
            422,
            "RANGO_SIN_REGISTROS",
            "No hay registros encadenados en ese rango.",
        )
    return Verificacion.model_validate(asdict(resultado))


@router.get(
    "/verificaciones",
    operation_id="AUDListarVerificaciones",
    response_model=PageVerificaciones,
    dependencies=_ROL_LECTURA,
    openapi_extra=_X_LECTURA,
)
def listar_verificaciones(
    request: Request,
    usuario: Lector,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> PageVerificaciones:
    """Últimas verificaciones, nocturnas (`ejecutadaPor` nulo) y manuales."""
    items, total = integridad.listar(page, page_size)
    audit.registrar(
        _evento(
            usuario,
            request,
            "AUD_LECTURA",
            "verificaciones",
            {"page": page},
            None,
        )
    )
    return PageVerificaciones(
        items=[Verificacion.model_validate(asdict(v)) for v in items],
        total=total,
        page=page,
        page_size=page_size,
    )


# E8-09 · Alertas de seguridad


@router.get(
    "/alertas",
    operation_id="AUDListarAlertas",
    response_model=PageAlertas,
    dependencies=_ROL_ADMIN,
    openapi_extra=_X_ADMIN,
)
def listar_alertas(
    request: Request,
    conn: Seg,
    usuario: Lector,
    estado: EstadoAlerta | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 25,
) -> PageAlertas:
    """Lista alertas de seguridad (nuevas primero, luego mas recientes) con total de nuevas."""
    pagina = alertas.listar_alertas(conn, estado, page, page_size)
    if _lectura_listado_nueva(usuario, "alertas"):
        audit.registrar(
            _evento(
                usuario,
                request,
                "AUD_ALERTA_LECTURA",
                f"alertas filas={pagina.total} nuevas={pagina.nuevas}",
                {"estado": estado, "page": page},
            )
        )
    return pagina


@router.get(
    "/alertas/{idAlerta}",
    operation_id="AUDDetalleAlerta",
    response_model=AlertaDetalle,
    dependencies=_ROL_ADMIN,
    openapi_extra=_X_ADMIN,
)
def detalle_alerta(
    id_alerta: Annotated[
        int, Path(alias="idAlerta", ge=1, le=9_223_372_036_854_775_807)
    ],
    request: Request,
    conn: Seg,
    usuario: Lector,
) -> AlertaDetalle:
    """Detalle de una alerta junto con los eventos de auditoria asociados."""
    detalle = alertas.detalle_alerta(conn, id_alerta)
    audit.registrar(
        _evento(
            usuario,
            request,
            "AUD_ALERTA_LECTURA",
            "alerta detalle",
            {"idAlerta": id_alerta},
            str(id_alerta),
        )
    )
    return detalle


@router.post(
    "/alertas/{idAlerta}/revision",
    operation_id="AUDRevisarAlerta",
    response_model=AlertaItem,
    dependencies=_ROL_ADMIN,
    openapi_extra=_X_ADMIN,
)
def revisar_alerta(
    id_alerta: Annotated[
        int, Path(alias="idAlerta", ge=1, le=9_223_372_036_854_775_807)
    ],
    datos: RevisionAlertaEntrada,
    request: Request,
    conn: Seg,
    usuario: Lector,
) -> AlertaItem:
    """Marca una alerta como Revisada dejando revisor, nota y fecha."""
    id_interno = exigir_id_interno(usuario.interno())
    alerta = alertas.revisar_alerta(conn, id_alerta, id_interno, datos.nota)
    conn.commit()
    audit.registrar(
        audit.EventoAuditoria(
            accion="AUD_ALERTA_REVISION",
            tabla="Auditoria.Alerta",
            id_registro=str(id_alerta),
            resultado="Exitoso",
            usuario=id_interno,
            ip=ip_cliente(request.scope),
            descripcion=f"revision alerta={id_alerta}",
            roles=usuario.roles_texto(),
            agencia=usuario.agencia(),
            sesion=usuario.id_sesion,
            cambios={"nota": datos.nota},
        )
    )
    return alerta


@router.get(
    "/reglas-alerta",
    operation_id="AUDListarReglasAlerta",
    response_model=list[ReglaAlertaItem],
    dependencies=_ROL_ADMIN,
    openapi_extra=_X_ADMIN,
)
def listar_reglas_alerta(
    request: Request,
    conn: Seg,
    usuario: Lector,
) -> list[ReglaAlertaItem]:
    """Lista las reglas configurables de alertas de seguridad."""
    reglas = alertas.listar_reglas(conn)
    if _lectura_listado_nueva(usuario, "reglas"):
        audit.registrar(
            _evento(
                usuario,
                request,
                "AUD_ALERTA_LECTURA",
                f"reglas total={len(reglas)}",
                {},
            )
        )
    return reglas


@router.put(
    "/reglas-alerta/{codigo}",
    operation_id="AUDActualizarReglaAlerta",
    status_code=202,
    response_model=SolicitudAceptada,
    dependencies=_ROL_ADMIN,
    openapi_extra=_X_ADMIN,
)
def solicitar_cambio_regla_alerta(
    codigo: Annotated[str, Path(pattern=r"^[A-Z0-9_]{1,50}$")],
    datos: ReglaAlertaEntrada,
    request: Request,
    actor: Actual,
    cola: Cola,
    usuario: Lector,
) -> SolicitudAceptada:
    """Solicita cambio a una regla de alerta mediante doble aprobacion (202)."""
    id_solicitud = cola.solicitar(
        actor,
        alertas.CODIGO_OPERACION_REGLA,
        Objetivo(alertas.TIPO_OBJETIVO_REGLA, codigo, None),
        datos.model_dump(mode="json", by_alias=True),
        datetime.now(ZoneInfo("America/Guayaquil")).date(),
        contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)
