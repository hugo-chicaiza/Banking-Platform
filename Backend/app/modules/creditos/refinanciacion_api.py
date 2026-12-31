"""Cotización de refinanciación o reestructuración con alcance de agencia."""

from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import ConfigDict, Field, StringConstraints
from sqlalchemy import Connection, text

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_permiso, require_roles
from app.core.security.operador import (
    encolar_evento,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.aprobaciones import identidad, reemplazo
from app.modules.auth import politica_roles
from app.modules.creditos import (
    configuracion,
    expediente,
    niveles,
    refinanciacion,
    refinanciacion_aplicacion,
    refinanciacion_decision,
    resolucion,
)
from app.modules.creditos.schemas import Simulacion

router = APIRouter(
    prefix="/creditos",
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
)


class EntradaCotizacion(CamelModel):
    model_config = ConfigDict(extra="forbid")
    tipo: refinanciacion.TipoRevision
    plazo_meses: int = Field(gt=0, le=600)
    capitalizar_interes: bool = False


class CotizacionRefinanciacion(CamelModel):
    id_situacion: int
    saldo_capital: Decimal
    interes_capitalizado: Decimal
    plan: Simulacion
    version_plan_vigente: int
    plan_vigente: Simulacion


@router.post(
    "/{idCredito}/refinanciaciones/cotizacion",
    operation_id="CRECotizarRefinanciacion",
    dependencies=[Depends(require_permiso("cre-refinanciar"))],
)
def cotizacion(
    idCredito: Annotated[int, Path(gt=0, le=9223372036854775807)],
    payload: EntradaCotizacion,
    conn: Annotated[Connection, Depends(cooperativa)],
    usuario: UsuarioActual,
) -> CotizacionRefinanciacion:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    with conn.begin():
        propuesta = refinanciacion.cotizar(
            conn,
            credito=idCredito,
            agencia=agencia,
            fecha=configuracion.fecha_contable(conn),
            tipo=payload.tipo,
            plazo=payload.plazo_meses,
            capitalizar_interes=payload.capitalizar_interes,
        )
        version, anterior = refinanciacion.consultar_plan_vigente(
            conn, idCredito, agencia
        )
    return CotizacionRefinanciacion(
        id_situacion=propuesta.situacion,
        saldo_capital=propuesta.saldo_capital,
        interes_capitalizado=propuesta.interes_capitalizado,
        plan=propuesta.plan,
        version_plan_vigente=version,
        plan_vigente=anterior,
    )


class EntradaSolicitud(EntradaCotizacion):
    referencia: UUID
    motivo: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)
    ]


@router.post(
    "/{idCredito}/refinanciaciones",
    status_code=202,
    operation_id="CRESolicitarRefinanciacion",
    dependencies=[Depends(require_permiso("cre-refinanciar"))],
)
def solicitar(
    idCredito: Annotated[int, Path(gt=0, le=9223372036854775807)],
    payload: EntradaSolicitud,
    conn: Annotated[Connection, Depends(cooperativa)],
    usuario: UsuarioActual,
    request: Request,
) -> refinanciacion.RecepcionRevision:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    actor = exigir_id_interno(usuario.interno())
    with conn.begin():
        solicitud, creada = refinanciacion.solicitar(
            conn,
            credito=idCredito,
            agencia=agencia,
            actor=actor,
            fecha=configuracion.fecha_contable(conn),
            datos=refinanciacion.SolicitudCambio(
                payload.referencia,
                payload.motivo,
                payload.tipo,
                payload.plazo_meses,
                payload.capitalizar_interes,
            ),
        )
        if creada:
            encolar_evento(
                conn,
                codigo="CRE_REFINANCIACION_SOLICITADA",
                sujeto=usuario.id_usuario,
                organizacion=usuario.id_organizacion,
                roles=list(usuario.roles),
                agencia=agencia,
                sesion=usuario.id_sesion,
                origen=ip_cliente(request.scope),
                canal="API",
                tabla="Credito.CreditoRevisionSolicitud",
                id_objetivo=str(solicitud.id_revision),
                descripcion="Solicitud de revisión de condiciones de crédito.",
                cambios={
                    "tipo": payload.tipo.value,
                    "nivelRequerido": solicitud.nivel_requerido,
                    "idCredito": idCredito,
                    "idUsuarioInterno": actor,
                },
            )
    return solicitud


@router.post(
    "/{idCredito}/refinanciaciones/{idRevision}/decision",
    operation_id="CREDecidirRefinanciacion",
    dependencies=[
        Depends(require_roles("APROBADOR_CREDITO")),
        Depends(require_permiso(resolucion.PERMISO)),
    ],
)
def decidir(
    idCredito: Annotated[int, Path(gt=0, le=9223372036854775807)],
    idRevision: Annotated[int, Path(gt=0, le=9223372036854775807)],
    payload: refinanciacion_decision.DecisionRevision,
    conn: Annotated[Connection, Depends(cooperativa)],
    usuario: UsuarioActual,
    request: Request,
    response: Response,
) -> refinanciacion_decision.ResultadoDecision:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    if usuario.id_organizacion is None:
        raise problema(
            403, "ORGANIZACION_NO_AUTORIZADA", "Se requiere una organización activa."
        )
    vigente = identidad.vigente(usuario.id_usuario, usuario.id_organizacion)
    vigente.alcance(agencia)
    if not reemplazo.usadas(usuario) and (
        "APROBADOR_CREDITO" not in vigente.roles
        or resolucion.PERMISO not in vigente.permisos
    ):
        raise problema(
            403, "SIN_PERMISO", "La identidad ya no puede decidir sobre créditos."
        )
    nivel = politica_roles.vigente().niveles.get("APROBADOR_CREDITO", 0)
    with conn.begin():
        resultado = refinanciacion_decision.decidir(
            conn,
            credito=idCredito,
            revision=idRevision,
            agencia=agencia,
            actor=vigente.id_interno,
            nivel=nivel,
            fecha=configuracion.fecha_contable(conn),
            datos=payload,
            usuario=usuario,
        )
        voto = conn.execute(
            text("""
                SELECT NivelJerarquia,Organo,Ponderacion FROM Credito.CreditoRevisionVoto
                WHERE IdRevision=:revision AND UsuarioID=:actor
            """),
            {"revision": idRevision, "actor": vigente.id_interno},
        ).one()
        # PAR-I06: revocado o vencido no decide; el delegante queda en el evento
        encargo = reemplazo.confirmar(usuario)
        encolar_evento(
            conn,
            codigo="CRE_REFINANCIACION_DECISION",
            sujeto=vigente.sujeto,
            organizacion=vigente.organizacion,
            roles=list(vigente.roles),
            agencia=agencia,
            sesion=usuario.id_sesion,
            origen=ip_cliente(request.scope),
            canal="API",
            tabla="Credito.CreditoRevisionSolicitud",
            id_objetivo=str(idRevision),
            descripcion="Decisión sobre la revisión de condiciones de crédito.",
            cambios={
                "estado": resultado.estado,
                "idCredito": idCredito,
                "decision": payload.decision,
                "nivel": voto.NivelJerarquia,
                "organo": voto.Organo,
                "ponderacion": voto.Ponderacion,
                "motivos": resultado.motivos,
                "idUsuarioInterno": vigente.id_interno,
                **({"encargos": encargo} if encargo else {}),
            },
        )
    response.headers["Cache-Control"] = "no-store"
    return resultado


@router.post(
    "/{idCredito}/refinanciaciones/{idRevision}/aplicacion",
    operation_id="CREAplicarRefinanciacion",
    dependencies=[
        Depends(require_roles("APROBADOR_CREDITO")),
        Depends(require_permiso(resolucion.PERMISO)),
    ],
)
def aplicar_revision(
    idCredito: Annotated[int, Path(gt=0, le=9223372036854775807)],
    idRevision: Annotated[int, Path(gt=0, le=9223372036854775807)],
    conn: Annotated[Connection, Depends(cooperativa)],
    usuario: UsuarioActual,
    request: Request,
    response: Response,
) -> refinanciacion_aplicacion.AplicacionRevision:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    if usuario.id_organizacion is None:
        raise problema(
            403, "ORGANIZACION_NO_AUTORIZADA", "Se requiere una organización activa."
        )
    vigente = identidad.vigente(usuario.id_usuario, usuario.id_organizacion)
    vigente.alcance(agencia)
    if (
        "APROBADOR_CREDITO" not in vigente.roles
        or resolucion.PERMISO not in vigente.permisos
    ):
        raise problema(
            403,
            "SIN_PERMISO",
            "La identidad ya no puede aplicar revisiones de crédito.",
        )
    nivel = politica_roles.vigente().niveles.get("APROBADOR_CREDITO", 0)
    with conn.begin():
        resultado, aplicada = refinanciacion_aplicacion.aplicar(
            conn,
            credito=idCredito,
            revision=idRevision,
            agencia=agencia,
            actor=vigente.id_interno,
            nivel=nivel,
        )
        if aplicada:
            encolar_evento(
                conn,
                codigo="CRE_REFINANCIACION_APLICADA",
                sujeto=vigente.sujeto,
                organizacion=vigente.organizacion,
                roles=list(vigente.roles),
                agencia=agencia,
                sesion=usuario.id_sesion,
                origen=ip_cliente(request.scope),
                canal="API",
                tabla="Credito.CreditoRevisionSolicitud",
                id_objetivo=str(idRevision),
                descripcion="Aplicación de revisión de condiciones de crédito.",
                cambios={
                    "idCredito": idCredito,
                    "versionPlan": resultado.version_plan,
                    "idAsiento": resultado.id_asiento,
                    "idUsuarioInterno": vigente.id_interno,
                },
            )
    response.headers["Cache-Control"] = "no-store"
    return resultado


class RevisionPendiente(CamelModel):
    id_credito: int
    id_revision: int
    numero_credito: str
    tipo: refinanciacion.TipoRevision
    estado: str
    capital: Decimal
    plazo_meses: int
    cuota_propuesta: Decimal
    interes_capitalizado: Decimal
    motivo: str
    # Falso si la decisión se rechazaría a quien consulta
    puede_decidir: bool


@router.get(
    "/refinanciaciones/pendientes",
    operation_id="CREBandejaRefinanciacion",
    dependencies=[
        Depends(require_roles("APROBADOR_CREDITO")),
        Depends(require_permiso(resolucion.PERMISO)),
    ],
)
def listar_pendientes(
    conn: Annotated[Connection, Depends(cooperativa)],
    usuario: UsuarioActual,
    response: Response,
) -> list[RevisionPendiente]:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    actor = exigir_id_interno(usuario.interno())
    nivel = politica_roles.vigente().niveles.get("APROBADOR_CREDITO", 0)
    documento = expediente.documento_operador(actor)
    delegaciones = reemplazo.acceso_de_credito(
        usuario, "creditos.refinanciacion.decidir"
    )
    fecha = configuracion.fecha_contable(conn)
    visible = niveles.nivel_visible(
        conn,
        actor,
        [d.delegante.id_interno for d in delegaciones or []],
        nivel,
        fecha,
    )
    filas = (
        conn.execute(
            text("""
        SELECT TOP(100) c.IdCredito AS id_credito,r.IdRevision AS id_revision,
               c.NumeroCredito AS numero_credito,r.Tipo AS tipo,r.Estado AS estado,
               r.Capital AS capital,r.PlazoMeses AS plazo_meses,r.Motivo AS motivo,
               r.InteresCapitalizado AS interes_capitalizado,
               CAST(COALESCE(JSON_VALUE(r.PlanPropuesto,'$.cuotaReferencial'),
                             JSON_VALUE(r.PlanPropuesto,'$.cuota_referencial'))
                    AS decimal(18,2)) AS cuota_propuesta,
               r.CreadoPor,r.IdSolicitud,r.NivelRequerido,s.IdGarante,titular.Identificacion
        FROM Credito.CreditoRevisionSolicitud r
        JOIN Credito.Credito c ON c.IdCredito=r.IdCredito
        JOIN Credito.CreditoSolicitud s ON s.IdSolicitud=r.IdSolicitud
        JOIN Clientes.Cliente titular ON titular.IdCliente=c.IdCliente
        WHERE r.FechaContable=:fecha AND c.IdAgencia=:agencia AND r.CreadoPor<>:actor AND r.NivelRequerido<=:nivel
          AND titular.Identificacion<>:doc
          AND NOT EXISTS(
            SELECT 1 FROM Credito.Garante g
            LEFT JOIN Clientes.Cliente garante ON garante.IdCliente=g.IdCliente
            WHERE (g.Identificacion=:doc OR garante.Identificacion=:doc)
              AND (g.IdGarante=s.IdGarante OR EXISTS(
                SELECT 1 FROM Credito.CreditoGarante v
                WHERE v.IdSolicitud=r.IdSolicitud AND v.IdGarante=g.IdGarante AND v.Estado='Activo'
              ))
          )
          AND (r.Estado='PENDIENTE_APLICACION' OR (r.Estado='PENDIENTE' AND NOT EXISTS(
             SELECT 1 FROM Credito.CreditoRevisionVoto v
             WHERE v.IdRevision=r.IdRevision AND v.UsuarioID=:actor)))
        ORDER BY r.FechaUTC,r.IdRevision
        """),
            {
                "agencia": agencia,
                "actor": actor,
                "nivel": visible,
                "doc": documento,
                "fecha": fecha,
            },
        )
        .mappings()
        .all()
    )
    response.headers["Cache-Control"] = "no-store"
    return [
        RevisionPendiente.model_validate(
            {
                **fila,
                "puede_decidir": refinanciacion_decision.puede_decidir(
                    conn,
                    fila,
                    agencia=agencia,
                    usuario=usuario,
                    delegaciones=delegaciones,
                    nivel=nivel,
                    fecha=fecha,
                ),
            }
        )
        for fila in filas
    ]
