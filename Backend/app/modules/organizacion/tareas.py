"""Aviso de fin de los encargos temporales (PAR-I06).

El vencimiento no depende de esta tarea: el encargo deja de valer por sus fechas.
"""

from datetime import UTC, date, datetime

from sqlalchemy import or_, select, update

from app.core.database.db import get_engine
from app.core.database.entidad import id_actual
from app.core.security import audit
from app.core.security.identidad_auditoria import SUJETO_SISTEMA
from app.core.tareas.ejecutor import Conteo
from app.modules.organizacion.organigrama import ENCARGO
from app.modules.parametros.service import hoy


def avisar_fin(fecha: date | None = None) -> Conteo:
    """Marca una sola vez los encargos terminados o revocados; la marca los publica
    a delegante y reemplazo en /organizacion/encargos/avisos."""
    corte = fecha or hoy()
    with get_engine("seguridad").begin() as conn:
        terminados = (
            conn.execute(
                select(ENCARGO.c.IdEncargo)
                .with_hint(ENCARGO, "WITH (UPDLOCK, ROWLOCK)", "mssql")
                .where(
                    ENCARGO.c.IdEntidad == id_actual(),
                    ENCARGO.c.FechaAvisoFinUTC.is_(None),
                    or_(
                        ENCARGO.c.Hasta < corte,
                        ENCARGO.c.FechaRevocacionUTC.is_not(None),
                    ),
                )
            )
            .scalars()
            .all()
        )
        for id_ in terminados:
            conn.execute(
                update(ENCARGO)
                .where(ENCARGO.c.IdEncargo == id_)
                .values(FechaAvisoFinUTC=datetime.now(UTC).replace(tzinfo=None))
            )
    for id_ in terminados:
        audit.registrar(
            audit.EventoAuditoria(
                accion="ORG_ENCARGO_FINALIZADO",
                tabla="Organizacion.Encargo",
                id_registro=str(id_),
                resultado="Exitoso",
                usuario=None,
                ip=None,
                descripcion=f"encargo={id_} terminado",
                canal="SISTEMA",
                sujeto=SUJETO_SISTEMA,
            )
        )
    return Conteo(len(terminados), len(terminados))
