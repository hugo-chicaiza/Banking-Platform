"""Cierra las sesiones de la cooperativa en curso que agotaron sus límites."""

from sqlalchemy import text

from app.core.database.db import get_engine
from app.core.database.entidad import id_actual
from app.core.tareas.ejecutor import Conteo
from app.modules.auth.sesiones import limites_sesion


def ejecutar() -> Conteo:
    minutos, horas = limites_sesion()
    entidad = id_actual()
    modificados = 0
    for _ in range(10):
        with get_engine("seguridad").begin() as conn:
            lote = conn.execute(
                text("""
                    SET NOCOUNT ON;
                    DECLARE @ahora datetime2(7) = SYSUTCDATETIME();
                    DECLARE @inicio datetime2(7) = DATEADD(hour, -:horas, @ahora);
                    DECLARE @actividad datetime2(7) = DATEADD(minute, -:minutos, @ahora);
                    DECLARE @cerradas TABLE (
                        HuellaSesion binary(32) PRIMARY KEY, Motivo varchar(12) NOT NULL
                    );

                    WITH lote AS (
                        SELECT TOP (100) HuellaSesion, InicioUTC, MotivoVencimiento
                        FROM Seguridad.SesionActividad WITH (UPDLOCK)
                        WHERE MotivoVencimiento IS NULL
                          AND IdEntidad = :entidad
                          AND (InicioUTC <= @inicio OR UltimaActividadUTC <= @actividad)
                        ORDER BY InicioUTC, HuellaSesion
                    )
                    UPDATE lote SET MotivoVencimiento =
                        CASE WHEN InicioUTC <= @inicio THEN 'Maximo' ELSE 'Inactividad' END
                    OUTPUT inserted.HuellaSesion, inserted.MotivoVencimiento INTO @cerradas;

                    INSERT Seguridad.SesionInvalidada (HuellaSesion, Motivo, ExpiraUTC)
                    SELECT c.HuellaSesion, c.Motivo, DATEADD(day, 1, @ahora)
                    FROM @cerradas c
                    WHERE NOT EXISTS (
                        SELECT 1 FROM Seguridad.SesionInvalidada i WITH (UPDLOCK, HOLDLOCK)
                        WHERE i.HuellaSesion = c.HuellaSesion
                    );

                    SELECT COUNT(*) FROM @cerradas;
                """),
                {"minutos": minutos, "horas": horas, "entidad": entidad},
            ).scalar_one()
        modificados += lote
        if lote < 100:
            break
    return Conteo(procesados=modificados, modificados=modificados)
