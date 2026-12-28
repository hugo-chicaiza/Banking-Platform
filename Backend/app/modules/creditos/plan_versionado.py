"""Durable coordination of a SQL plan reference with institutional document storage."""

import logging
from datetime import date
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.core.database.db import get_engine
from app.core.documentos import (
    Documento,
    EntidadNoResuelta,
    ErrorDocumento,
    obtener_servicio,
    problema_documento,
)
from app.core.pdf.institucion import institucion_actual
from app.modules.creditos import plan_pdf
from app.modules.creditos.schemas import Simulacion

logger = logging.getLogger(__name__)


def leer_pdf(clave: str, hash_esperado: bytes, almacenado: bool) -> Documento:
    if not almacenado:
        raise problema(
            503, "PLAN_NO_DISPONIBLE", "El PDF de esta versión no quedó almacenado."
        )
    if get_settings().creditos_omitir_mongo_plan_pdf:
        raise problema(
            503,
            "PLAN_NO_DISPONIBLE",
            "La descarga del PDF está suspendida temporalmente.",
        )
    return plan_pdf.leer_plan_pdf(obtener_servicio(), clave, hash_esperado)


def generar_pdf(
    conn: Connection, id_: int, version: int, fecha: date, plan: Simulacion
) -> bytes:
    return plan_pdf.generar_plan_pdf(
        id_solicitud=id_,
        version=version,
        fecha_plan=fecha,
        cuotas=plan.plan,
        institucion=institucion_actual(conn),
        generado_por="Cooperativa",
        interes_previo_revision=plan.interes_previo_revision,
    )


def guardar_plan(
    conn: Connection,
    id_: int,
    plan: Simulacion,
    fecha: date,
    *,
    version_minima: int = 1,
) -> int:
    siguiente = conn.execute(
        text("""
        SELECT COALESCE(MAX(VersionPlan),0)+1
        FROM Credito.CreditoPlanDocumento WHERE IdSolicitud=:id
    """),
        {"id": id_},
    ).scalar_one()
    version = max(siguiente, version_minima)
    clave = uuid4()
    almacenar_pdf = not get_settings().creditos_omitir_mongo_plan_pdf
    try:
        contenido = generar_pdf(conn, id_, version, fecha, plan)
        if almacenar_pdf:
            # La reserva precede la escritura externa para poder reconciliar un rollback.
            with get_engine("cooperativa").begin() as recuperacion:
                recuperacion.execute(
                    text("""
                    INSERT Credito.CreditoPlanPendiente(ClaveDocumento,IdSolicitud)
                    VALUES(:clave,:id)
                    """),
                    {"clave": clave.hex, "id": id_},
                )
            documentos = obtener_servicio()
            ref = plan_pdf.guardar_plan_pdf(documentos, contenido, clave)
            hash_ = bytes.fromhex(ref.sha256)
            plan_pdf.leer_plan_pdf(documentos, ref.clave, hash_)
        else:
            hash_ = sha256(contenido).digest()
    except EntidadNoResuelta as exc:
        raise problema_documento(exc) from None
    except ErrorDocumento as exc:
        logger.warning(
            "plan de crédito: error documental tipo=%s",
            type(exc).__name__,
        )
        raise problema(
            503, "PLAN_NO_DISPONIBLE", "No se pudo guardar el plan de aprobacion."
        ) from exc
    conn.execute(
        text("""
        INSERT Credito.CreditoPlanDocumento
            (IdSolicitud,VersionPlan,ClaveDocumento,HashSha256,Tamano,FechaPlan,PlanEstructurado,PdfAlmacenado)
        VALUES(:id,:version,:clave,:hash,:tamano,:fecha,:plan,:almacenado)
    """),
        {
            "id": id_,
            "version": version,
            "clave": clave.hex,
            "hash": hash_,
            "tamano": len(contenido),
            "plan": plan.model_dump_json(),
            "almacenado": almacenar_pdf,
            "fecha": fecha,
        },
    )
    if almacenar_pdf:
        conn.execute(
            text(
                "DELETE FROM Credito.CreditoPlanPendiente WHERE ClaveDocumento=:clave"
            ),
            {"clave": clave.hex},
        )
    return int(version)
