"""Instrumentos de demostración asociados a una versión inmutable del plan en QA."""

from typing import Annotated
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy import Connection, text

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.config.settings import get_settings
from app.core.database.db import get_engine
from app.core.documentos import (
    EntidadNoResuelta,
    ErrorDocumento,
    obtener_servicio,
    problema_documento,
)
from app.core.pdf import Institucion, respuesta_pdf
from app.core.security.auth import UsuarioActual, require_permiso, require_roles
from app.core.security.operador import (
    auditar,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.creditos import plan_versionado
from app.modules.creditos.instrumentos_qa import (
    PROPUESTAS,
    DatosInstrumentoQA,
    TipoInstrumento,
    renderizar_propuesta_qa,
)
from app.modules.creditos.plan_pdf import leer_plan_pdf
from app.modules.creditos.schemas import Simulacion
from app.modules.creditos.solicitudes_api import IdSolicitud

_LOCAL = {"127.0.0.1", "localhost", "::1"}
_BASE = "CooperativaDB_E7_Actual_Lab"


def exigir_laboratorio() -> None:
    s = get_settings()
    mongo = urlsplit(s.mongo_uri.get_secret_value())
    if not (
        s.e907_instrumentos_demo
        and s.app_env == "development"
        and s.cooperativa_db_name == _BASE
        and s.seguridad_db_name == "SeguridadDB_E7_Actual_Lab"
        and s.cooperativa_db_server in _LOCAL
        and s.seguridad_db_server in _LOCAL
        and s.mongo_db == "banking_e9_qa"
        and mongo.scheme == "mongodb"
        and mongo.hostname in _LOCAL
        and "," not in mongo.netloc
    ):
        raise problema(
            404, "DEMO_NO_DISPONIBLE", "Este laboratorio no está habilitado."
        )


router = APIRouter(
    prefix="/creditos/solicitudes",
    route_class=ProblemDetailsRoute,
    dependencies=[
        Depends(require_roles("ASESOR")),
        Depends(require_permiso("cre-documento")),
        Depends(exigir_laboratorio),
    ],
)
_RUTA = "/{idSolicitud}/planes/{version}/instrumentos-demo/{tipo}"
Version = Annotated[int, Path(gt=0, le=32767)]


class ReferenciaDemo(CamelModel):
    tipo: TipoInstrumento
    version_plan: int
    version_plantilla: str
    sha256: str


def _plan(conn: Connection, id_: int, version: int, usuario: UsuarioActual):
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    actor = exigir_id_interno(usuario.interno())
    fila = (
        conn.execute(
            text("""
        SELECT s.Estado,s.SistemaAmortizacion,p.PlanEstructurado,p.FechaPlan,
               p.ClaveDocumento,p.HashSha256,p.PdfAlmacenado
        FROM Credito.CreditoSolicitud s WITH (UPDLOCK,HOLDLOCK)
        JOIN Credito.CreditoPlanDocumento p ON p.IdSolicitud=s.IdSolicitud
        WHERE DB_NAME()=:base AND s.IdSolicitud=:id AND p.VersionPlan=:version
              AND s.CreadoPor=:actor AND s.IdAgencia=:agencia
    """),
            {
                "base": _BASE,
                "id": id_,
                "version": version,
                "actor": actor,
                "agencia": agencia,
            },
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "PLAN_NO_ENCONTRADO", "El plan no existe.")
    return fila


def _buscar(conn, parametros):
    return (
        conn.execute(
            text("""
        SELECT ClaveDocumento,HashSha256,VersionPlantilla FROM Credito.CreditoInstrumentoDemo
        WHERE IdSolicitud=:id AND VersionPlan=:version AND Tipo=:tipo
    """),
            parametros,
        )
        .mappings()
        .one_or_none()
    )


def _generar(conn, parametros, fila, tipo):
    if fila["Estado"] != "APROBADA" or not fila["PlanEstructurado"]:
        raise problema(
            409, "PLAN_NO_DISPONIBLE", "Se requiere el plan estructurado aprobado."
        )
    plan = Simulacion.model_validate_json(fila["PlanEstructurado"])
    if not plan.plan:
        raise problema(409, "PLAN_NO_DISPONIBLE", "El plan no contiene cuotas.")
    datos = DatosInstrumentoQA(
        numero_solicitud=f"QA-{parametros['id']}",
        titular_sintetico="Titular de prueba",
        fecha=fila["FechaPlan"],
        monto=plan.plan[0].saldo_inicial,
        plazo_meses=len(plan.plan),
        sistema=fila["SistemaAmortizacion"].upper(),
        version_plan=parametros["version"],
        plan=plan,
    )
    plan_versionado.leer_pdf(
        fila["ClaveDocumento"], bytes(fila["HashSha256"]), fila["PdfAlmacenado"]
    )
    servicio = obtener_servicio()
    contenido = renderizar_propuesta_qa(
        tipo, datos, Institucion(nombre="Cooperativa de prueba")
    )
    clave = uuid4()
    with get_engine("cooperativa").begin() as reserva:
        reserva.execute(
            text(
                "INSERT Credito.CreditoPlanPendiente(ClaveDocumento,IdSolicitud) VALUES(:clave,:id)"
            ),
            {"clave": clave.hex, "id": parametros["id"]},
        )
    ref = servicio.guardar(
        contenido,
        origen="creditos",
        generado_por_sistema=True,
        tipos=("application/pdf",),
        clave_reservada=clave,
    )
    digest = bytes.fromhex(ref.sha256)
    leer_plan_pdf(servicio, ref.clave, digest)
    conn.execute(
        text("""
        INSERT Credito.CreditoInstrumentoDemo(IdSolicitud,VersionPlan,Tipo,VersionPlantilla,ClaveDocumento,HashSha256)
        VALUES(:id,:version,:tipo,:plantilla,:clave,:digest)
    """),
        {
            **parametros,
            "plantilla": PROPUESTAS[tipo].version,
            "clave": ref.clave,
            "digest": digest,
        },
    )
    conn.execute(
        text("DELETE FROM Credito.CreditoPlanPendiente WHERE ClaveDocumento=:clave"),
        {"clave": ref.clave},
    )
    return ReferenciaDemo(
        tipo=tipo,
        version_plan=parametros["version"],
        version_plantilla=PROPUESTAS[tipo].version,
        sha256=ref.sha256,
    )


@router.post(_RUTA, openapi_extra={"x-roles": ["ASESOR"]})
def generar(
    idSolicitud: IdSolicitud,
    version: Version,
    tipo: TipoInstrumento,
    usuario: UsuarioActual,
    request: Request,
    response: Response,
) -> ReferenciaDemo:
    parametros = {"id": idSolicitud, "version": version, "tipo": tipo}
    with (
        auditar(
            "CRE_DOCUMENTO_GENERADO",
            "Credito.CreditoSolicitud",
            usuario,
            ip_cliente(request.scope),
            "instrumento de prueba",
            str(idSolicitud),
        ) as evento,
        get_engine("cooperativa").begin() as conn,
    ):
        fila = _plan(conn, idSolicitud, version, usuario)
        existente = _buscar(conn, parametros)
        try:
            if existente is None:
                ref = _generar(conn, parametros, fila, tipo)
            else:
                digest = bytes(existente["HashSha256"])
                leer_plan_pdf(obtener_servicio(), existente["ClaveDocumento"], digest)
                ref = ReferenciaDemo(
                    tipo=tipo,
                    version_plan=version,
                    version_plantilla=existente["VersionPlantilla"],
                    sha256=digest.hex(),
                )
        except EntidadNoResuelta as exc:
            raise problema_documento(exc) from None
        except ErrorDocumento as exc:
            raise problema(
                503, "DOCUMENTO_NO_DISPONIBLE", "No se pudo verificar el documento."
            ) from exc
        evento.confirmar(
            conn, cambios={"tipo": tipo, "version": version, "borrador": True}
        )
    response.headers["Cache-Control"] = "no-store"
    return ref


@router.get(_RUTA, response_class=Response, openapi_extra={"x-roles": ["ASESOR"]})
def descargar(
    idSolicitud: IdSolicitud,
    version: Version,
    tipo: TipoInstrumento,
    usuario: UsuarioActual,
    request: Request,
) -> Response:
    with (
        auditar(
            "CRE_DOCUMENTO_DESCARGADO",
            "Credito.CreditoSolicitud",
            usuario,
            ip_cliente(request.scope),
            "descarga de borrador",
            str(idSolicitud),
        ) as evento,
        get_engine("cooperativa").begin() as conn,
    ):
        _plan(conn, idSolicitud, version, usuario)
        fila = _buscar(conn, {"id": idSolicitud, "version": version, "tipo": tipo})
        if fila is None:
            raise problema(
                404, "DOCUMENTO_NO_ENCONTRADO", "No existe el instrumento de prueba."
            )
        try:
            pdf = leer_plan_pdf(
                obtener_servicio(), fila["ClaveDocumento"], bytes(fila["HashSha256"])
            )
        except EntidadNoResuelta as exc:
            raise problema_documento(exc) from None
        except ErrorDocumento as exc:
            raise problema(
                503, "DOCUMENTO_NO_DISPONIBLE", "No se pudo verificar el documento."
            ) from exc
        evento.confirmar(
            conn, cambios={"tipo": tipo, "version": version, "borrador": True}
        )
    return respuesta_pdf(pdf.contenido, f"BORRADOR-QA-{tipo}-v{version}.pdf")
