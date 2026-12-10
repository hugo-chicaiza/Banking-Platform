"""Durable coordination of a SQL plan reference with institutional document storage."""

from datetime import date
from uuid import uuid4

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.core.documentos.servicio import ErrorDocumento, obtener_servicio
from app.core.pdf.institucion import institucion_actual
from app.modules.creditos import plan_pdf
from app.modules.creditos.schemas import Simulacion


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
    # Commit the recovery intent before the external write. The request keeps the
    # application row locked until the business transaction commits or rolls back.
    with get_engine("cooperativa").begin() as recuperacion:
        recuperacion.execute(
            text("""
            INSERT Credito.CreditoPlanPendiente(ClaveDocumento,IdSolicitud) VALUES(:clave,:id)
        """),
            {"clave": clave.hex, "id": id_},
        )
    try:
        documentos = obtener_servicio()
        ref = plan_pdf.guardar_plan_pdf(
            documentos,
            id_solicitud=id_,
            version=version,
            fecha_plan=fecha,
            cuotas=plan.plan,
            institucion=institucion_actual(conn),
            generado_por="Cooperativa",
            clave_reservada=clave,
            interes_previo_revision=plan.interes_previo_revision,
        )
        plan_pdf.leer_plan_pdf(documentos, ref.clave, bytes.fromhex(ref.sha256))
    except ErrorDocumento as exc:
        raise problema(
            503, "PLAN_NO_DISPONIBLE", "No se pudo guardar el plan de aprobacion."
        ) from exc
    conn.execute(
        text("""
        INSERT Credito.CreditoPlanDocumento(IdSolicitud,VersionPlan,ClaveDocumento,HashSha256,Tamano,FechaPlan,PlanEstructurado)
        VALUES(:id,:version,:clave,:hash,:tamano,:fecha,:plan)
    """),
        {
            "id": id_,
            "version": version,
            "clave": ref.clave,
            "hash": bytes.fromhex(ref.sha256),
            "tamano": ref.tamano,
            "plan": plan.model_dump_json(),
            "fecha": fecha,
        },
    )
    conn.execute(
        text("DELETE FROM Credito.CreditoPlanPendiente WHERE ClaveDocumento=:clave"),
        {"clave": clave.hex},
    )
    return int(version)
