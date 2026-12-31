"""Rutas de certificados sujetas a las funciones existentes de Cuentas y Contabilidad."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    problema,
    solo_parametros,
)
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.pdf.respuesta import respuesta_pdf, respuestas_pdf
from app.core.security.auth import Usuario, UsuarioActual, require_auth, require_roles
from app.core.security.modulos import require_modulo
from app.core.security.operador import (
    IdInterno,
    auditar,
    exigir_agencia,
    exigir_id_interno,
)
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.cuentas import (
    aportes,
    aportes_automaticos,
    aportes_debito,
    aportes_pago,
    certificados_libro,
)
from app.modules.parametros.service import hoy

router = APIRouter(
    tags=["cuentas"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_auth), Depends(solo_parametros())],
)
_AutorizarContabilidad = Annotated[Usuario, Depends(require_roles("CONTADOR"))]
_ROLES_CONTROL_ANUAL = frozenset({"CONTADOR", "ADMIN"})


def _exigir_contador(usuario: _AutorizarContabilidad) -> None:
    # La función de cierre mensual se comparte con otros roles. El acta de asamblea
    # y la asignación anual solo se registran por Contabilidad con rol CONTADOR.
    if "CONTADOR" not in usuario.roles:
        raise problema(403, "SIN_PERMISO", "No tiene permiso para esta operación.")


def _exigir_lector_control(usuario: UsuarioActual) -> None:
    if _ROLES_CONTROL_ANUAL.isdisjoint(usuario.roles):
        raise problema(
            403, "SIN_PERMISO", "No tiene permiso para consultar el control anual."
        )


router_contabilidad = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    # Cuelga de contabilidad: además necesita cuentas
    dependencies=[Depends(solo_parametros()), Depends(require_modulo("cuentas"))],
)
Db = Annotated[Connection, Depends(cooperativa)]
IdCuenta = Annotated[int, Path(gt=0, le=2147483647)]
_Lectores = ("ASESOR", "SUPERVISOR", "ADMIN", "CUMPLIMIENTO")
Lector = Annotated[Usuario, Depends(require_roles(*_Lectores))]
Solicitante = Annotated[Usuario, Depends(require_roles(*sorted(aportes.ROLES)))]


@router.get(
    "/cuentas/{idCuenta}/liquidacion-aportes",
    operation_id="CTACertificadosResumen",
    response_model=aportes.ResumenCertificados,
    openapi_extra={"x-roles": list(_Lectores)},
)
def consultar_aportes(
    idCuenta: IdCuenta, usuario: Lector, conn: Db
) -> aportes.ResumenCertificados:
    return aportes.resumen(conn, idCuenta, exigir_agencia(usuario))


_LectoresLibro = ("CAJERO", *_Lectores)
_EmisoresCopia = ("CAJERO", "ASESOR", "SUPERVISOR", "ADMIN")


@router.get(
    "/cuentas/{idCuenta}/certificados-aportacion",
    operation_id="CTACertificadosLibro",
    openapi_extra={"x-roles": list(_LectoresLibro)},
)
def consultar_libro(
    idCuenta: IdCuenta,
    usuario: Annotated[Usuario, Depends(require_roles(*_LectoresLibro))],
    conn: Db,
    response: Response,
) -> list[certificados_libro.CertificadoAportacion]:
    """Certificados de la cuenta con su historial de emisión, anulación y redención."""
    response.headers["Cache-Control"] = "no-store"
    return certificados_libro.listar(conn, usuario, idCuenta)


@router.post(
    "/cuentas/{idCuenta}/certificados-aportacion/{idCertificado}/copias",
    operation_id="CTACertificadoCopia",
    response_class=Response,
    responses=respuestas_pdf("Certificado de aportación en PDF"),
    openapi_extra={"x-roles": list(_EmisoresCopia)},
)
def emitir_copia(
    idCuenta: IdCuenta,
    idCertificado: Annotated[int, Path(gt=0, le=9223372036854775807)],
    usuario: Annotated[Usuario, Depends(require_roles(*_EmisoresCopia))],
    conn: Db,
    request: Request,
) -> Response:
    """Cada copia lleva su propio código de verificación."""
    contenido, numero = certificados_libro.emitir_copia(
        conn, usuario, idCuenta, idCertificado, ip_cliente(request.scope)
    )
    return respuesta_pdf(contenido, f"certificado-{numero}")


@router.post(
    "/cuentas/{idCuenta}/liquidacion-aportes",
    operation_id="CTACertificadosLiquidacion",
    response_model=SolicitudAceptada,
    status_code=202,
    openapi_extra={"x-roles": sorted(aportes.ROLES)},
)
def solicitar_liquidacion(
    idCuenta: IdCuenta,
    datos: aportes.SolicitarLiquidacion,
    usuario: Solicitante,
    request: Request,
    actor: aprobaciones.Actual,
    cola: aprobaciones.Cola,
) -> SolicitudAceptada:
    agencia = exigir_agencia(usuario)
    id_ = cola.solicitar(
        actor,
        aportes.CODIGO,
        Objetivo(aportes.TIPO, str(idCuenta), agencia),
        datos.model_dump(mode="json"),
        hoy(),
        aprobaciones.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_)


@router.post(
    "/cuentas/{idCuenta}/liquidacion-aportes/pago-ahorro",
    operation_id="CTACertificadosPagoAhorro",
    response_model=aportes_pago.RedencionPagada,
    openapi_extra={"x-roles": sorted(aportes.ROLES)},
)
def pagar_en_ahorro(
    idCuenta: IdCuenta,
    datos: aportes_pago.RedimirEnAhorro,
    usuario: Solicitante,
    conn: Db,
    interno: IdInterno,
    request: Request,
    clave: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=8,
            max_length=64,
            pattern=r"^[A-Za-z0-9_-]+$",
        ),
    ],
) -> aportes_pago.RedencionPagada:
    if len(request.headers.getlist("idempotency-key")) != 1:
        raise problema(
            400, "CABECERA_INVALIDA", "Envíe una sola clave de idempotencia."
        )
    agencia = exigir_agencia(usuario)
    actor = exigir_id_interno(interno)
    ip = ip_cliente(request.scope)
    with (
        auditar(
            "APO_REDENCION_PAGADA",
            "Transacciones.Transaccion",
            usuario,
            ip,
            "Pago de redención a ahorro.",
            solo_fallos=True,
        ) as auditoria,
        conn.begin(),
    ):
        return aportes_pago.pagar_en_ahorro(
            conn,
            idCuenta,
            datos.id_cuenta_destino,
            agencia,
            actor,
            clave,
            ip,
            auditoria,
        )


IdAporte = Annotated[int, Path(gt=0, le=2**53 - 1)]
_Verificadores = ("SUPERVISOR", "ADMIN")
_Suspenden = ("ASESOR", "SUPERVISOR", "ADMIN")


@router.get(
    "/cuentas/{idCuenta}/aportes-automaticos",
    operation_id="CTAAportesAutomaticos",
    openapi_extra={"x-roles": list(_Lectores)},
)
def consultar_aportes_automaticos(
    idCuenta: IdCuenta, usuario: Lector, conn: Db, response: Response
) -> aportes_automaticos.AportesAutomaticos:
    """Autorizaciones de la cuenta y sus últimos cobros, con el motivo de los no cobrados."""
    response.headers["Cache-Control"] = "no-store"
    return aportes_automaticos.consultar(
        conn, idCuenta, exigir_agencia(usuario), usuario.interno(), hoy()
    )


@router.get(
    "/cuentas/{idCuenta}/aportes-automaticos/opciones",
    operation_id="CTAAporteAutomaticoOpciones",
    openapi_extra={"x-roles": sorted(aportes.ROLES)},
)
def opciones_aporte_automatico(
    idCuenta: IdCuenta, usuario: Solicitante, conn: Db, response: Response
) -> aportes_automaticos.OpcionesAporte:
    """Ahorros, créditos y documentos del cliente que admite una autorización nueva."""
    response.headers["Cache-Control"] = "no-store"
    return aportes_automaticos.opciones(conn, idCuenta, exigir_agencia(usuario))


@router.post(
    "/cuentas/{idCuenta}/aportes-automaticos",
    operation_id="CTAAporteAutomaticoRegistrar",
    status_code=201,
    openapi_extra={"x-roles": sorted(aportes.ROLES)},
)
def registrar_aporte_automatico(
    idCuenta: IdCuenta,
    datos: aportes_automaticos.NuevaAutorizacion,
    usuario: Solicitante,
    conn: Db,
    interno: IdInterno,
    request: Request,
) -> aportes_automaticos.AutorizacionCreada:
    """Queda pendiente hasta que otra persona verifique el documento firmado."""
    id_ = aportes_automaticos.registrar(
        conn,
        usuario,
        exigir_id_interno(interno),
        exigir_agencia(usuario),
        idCuenta,
        datos,
        hoy(),
        ip_cliente(request.scope),
    )
    return aportes_automaticos.AutorizacionCreada(id_aporte_automatico=id_)


@router.post(
    "/cuentas/{idCuenta}/aportes-automaticos/{idAporte}/verificacion",
    operation_id="CTAAporteAutomaticoVerificar",
    status_code=204,
    openapi_extra={"x-roles": list(_Verificadores)},
)
def verificar_aporte_automatico(
    idCuenta: IdCuenta,
    idAporte: IdAporte,
    datos: aportes_automaticos.Verificacion,
    usuario: Annotated[Usuario, Depends(require_roles(*_Verificadores))],
    conn: Db,
    interno: IdInterno,
    request: Request,
) -> Response:
    aportes_automaticos.verificar(
        conn,
        usuario,
        exigir_id_interno(interno),
        exigir_agencia(usuario),
        idCuenta,
        idAporte,
        datos,
        hoy(),
        datetime.now(UTC),
        ip_cliente(request.scope),
    )
    return Response(status_code=204)


@router.post(
    "/cuentas/{idCuenta}/aportes-automaticos/{idAporte}/suspension",
    operation_id="CTAAporteAutomaticoSuspender",
    status_code=204,
    openapi_extra={"x-roles": list(_Suspenden)},
)
def suspender_aporte_automatico(
    idCuenta: IdCuenta,
    idAporte: IdAporte,
    datos: aportes_automaticos.Suspension,
    usuario: Annotated[Usuario, Depends(require_roles(*_Suspenden))],
    conn: Db,
    interno: IdInterno,
    request: Request,
) -> Response:
    """Rige de inmediato. Para reanudar se registra otra autorización."""
    aportes_automaticos.suspender(
        conn,
        usuario,
        exigir_id_interno(interno),
        exigir_agencia(usuario),
        idCuenta,
        idAporte,
        datos,
        datetime.now(UTC),
        ip_cliente(request.scope),
    )
    return Response(status_code=204)


@router.post(
    "/cuentas/{idCuenta}/aportes-automaticos/cobros/{idCobro}/reverso",
    operation_id="CTAAporteAutomaticoReversar",
    status_code=202,
    openapi_extra={"x-roles": sorted(aportes.ROLES)},
)
def solicitar_reverso_aporte(
    idCuenta: IdCuenta,
    idCobro: IdAporte,
    datos: aportes_debito.SolicitarReverso,
    usuario: Solicitante,
    conn: Db,
    request: Request,
    actor: aprobaciones.Actual,
    cola: aprobaciones.Cola,
) -> SolicitudAceptada:
    """Otra persona lo aprueba. Devuelve el dinero a ahorros y anula el certificado."""
    agencia = exigir_agencia(usuario)
    transaccion = aportes_debito.transaccion_de_cobro(conn, idCuenta, idCobro, agencia)
    propuesta = aportes_debito.PropuestaReversoAporte(
        motivo=datos.motivo,
        organizacion=actor.organizacion,
        ip=ip_cliente(request.scope) or "",
    )
    id_ = cola.solicitar(
        actor,
        aportes_debito.CODIGO_REVERSO,
        Objetivo(aportes_debito.OBJETIVO, str(transaccion), agencia),
        propuesta.model_dump(mode="json"),
        hoy(),
        aprobaciones.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_)


@router_contabilidad.post(
    "/aprobacion-estados",
    operation_id="CONRegistrarAprobacionEstados",
    status_code=204,
    dependencies=[Depends(_exigir_contador)],
    openapi_extra={"x-roles": ["CONTADOR"]},
)
def registrar_aprobacion_estados(
    datos: aportes.RegistrarAsamblea,
    conn: Db,
    usuario: UsuarioActual,
    interno: IdInterno,
    request: Request,
) -> Response:
    actor = exigir_id_interno(interno)
    with (
        auditar(
            "CON_APROBACION_ESTADOS",
            "Contabilidad.AprobacionEstados",
            usuario,
            ip_cliente(request.scope),
            "Registro de aprobación de estados por la asamblea.",
            str(datos.anio_ejercicio),
            solo_fallos=True,
        ) as registro,
        conn.begin(),
    ):
        if aportes.registrar_asamblea(conn, datos, actor, hoy()):
            registro.confirmar(
                conn, cambios={"fechaAprobacion": datos.fecha_aprobacion.isoformat()}
            )
    return Response(status_code=204)


@router_contabilidad.get(
    "/redenciones-aportes/control-anual",
    operation_id="CONControlAnualRedencionesAportes",
    dependencies=[Depends(_exigir_lector_control)],
    openapi_extra={"x-roles": sorted(_ROLES_CONTROL_ANUAL)},
)
def consultar_control_anual(conn: Db) -> aportes.ControlAnualRedenciones:
    """Consulta el tope institucional y su distribución por agencia de la cuenta."""
    return aportes.control_anual(conn, aportes.fecha_contable(conn))


@router_contabilidad.post(
    "/redenciones-aportes/asignacion",
    operation_id="CONAsignarRedencionesAportes",
    response_model=aportes.AsignacionAnual,
    dependencies=[Depends(_exigir_contador)],
    openapi_extra={"x-roles": ["CONTADOR"]},
)
def asignar_redenciones(
    conn: Db,
    usuario: UsuarioActual,
    interno: IdInterno,
    request: Request,
) -> aportes.AsignacionAnual:
    exigir_id_interno(interno)
    with (
        auditar(
            "APO_ASIGNACION_ANUAL",
            "Cuentas.AsignacionRedencion",
            usuario,
            ip_cliente(request.scope),
            "Asignación anual del tope de redenciones.",
            solo_fallos=True,
        ) as registro,
        conn.begin(),
    ):
        resultado = aportes.asignar_redenciones(conn, aportes.fecha_contable(conn))
        if resultado.solicitudes:
            registro.confirmar(
                conn,
                id_objetivo=str(resultado.anio),
                cambios=resultado.model_dump(mode="json"),
            )
    return resultado
