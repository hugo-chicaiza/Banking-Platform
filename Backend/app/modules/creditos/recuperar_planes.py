"""Recovery for provisional plan files written before the SQL commit."""

from sqlalchemy import text

from app.core.database.db import get_engine
from app.core.database.entidad import recorrer_entidades
from app.core.documentos.servicio import obtener_servicio


def recuperar() -> int:
    """Una pasada por cada entidad activa: el documento se cifra y filtra por la suya."""
    return sum(recorrer_entidades(lambda _: _recuperar_en_curso()))


def _recuperar_en_curso() -> int:
    motor = get_engine("cooperativa")
    with motor.connect() as conn:
        pendientes = conn.execute(
            text("""
            SELECT TOP(100) IdSolicitud,ClaveDocumento FROM Credito.CreditoPlanPendiente
            WHERE CreadoUTC<=DATEADD(minute,-15,SYSUTCDATETIME()) ORDER BY CreadoUTC
        """)
        ).all()
    recuperados = 0
    for id_, clave in pendientes:
        with motor.begin() as conn:
            # Lock in the same order as the request and recheck after it commits.
            conn.execute(
                text("""
                SELECT IdSolicitud FROM Credito.CreditoSolicitud WITH(UPDLOCK,HOLDLOCK)
                WHERE IdSolicitud=:id
            """),
                {"id": id_},
            ).first()
            pendiente = conn.execute(
                text("""
                SELECT 1 FROM Credito.CreditoPlanPendiente WITH(UPDLOCK,HOLDLOCK)
                WHERE ClaveDocumento=:clave
            """),
                {"clave": clave},
            ).scalar()
            if not pendiente:
                continue
            publicado = conn.execute(
                text("""
                SELECT 1 FROM Credito.CreditoPlanDocumento WHERE ClaveDocumento=:clave
                UNION ALL SELECT 1 FROM Credito.CreditoFirmaSolicitud WHERE ClaveDocumento=:clave
            """),
                {"clave": clave},
            ).scalar()
            if not publicado:
                obtener_servicio().eliminar(clave, estricto=True)
            conn.execute(
                text(
                    "DELETE FROM Credito.CreditoPlanPendiente WHERE ClaveDocumento=:clave"
                ),
                {"clave": clave},
            )
            recuperados += 1
    return recuperados


if __name__ == "__main__":
    print(f"Pendientes reconciliados: {recuperar()}")
