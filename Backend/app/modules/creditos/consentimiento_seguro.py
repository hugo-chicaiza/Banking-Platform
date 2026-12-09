"""Aceptación inmutable de las condiciones del seguro de la versión aprobada."""

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.creditos.schemas import CondicionesSeguro


def coincide_con_solicitud(
    conn: Connection, solicitud: int, seguro: CondicionesSeguro
) -> bool:
    return bool(
        conn.execute(
            text("""
            SELECT 1 FROM Credito.ConsentimientoSeguroSolicitud WITH (HOLDLOCK)
            WHERE IdSolicitud=:id AND Huella=:huella
        """),
            {"id": solicitud, "huella": seguro.huella},
        ).scalar_one_or_none()
    )


def vincular(
    conn: Connection,
    solicitud: int,
    version: int,
    seguro: CondicionesSeguro,
    *,
    referencia: str | None = None,
    actor: int | None = None,
) -> None:
    if referencia is None and not coincide_con_solicitud(conn, solicitud, seguro):
        raise problema(
            409,
            "CONSENTIMIENTO_SEGURO_REQUERIDO",
            "El titular debe aceptar las condiciones definitivas.",
        )
    conn.execute(
        text("""
            INSERT Credito.ConsentimientoSeguroPlan
                (IdSolicitud,VersionPlan,Huella,Condiciones,ReferenciaAceptacion,RegistradoPor)
            VALUES(:id,:version,:huella,:condiciones,:referencia,:actor)
        """),
        {
            "id": solicitud,
            "version": version,
            "huella": seguro.huella,
            "condiciones": seguro.model_dump_json(),
            "referencia": referencia,
            "actor": actor,
        },
    )
