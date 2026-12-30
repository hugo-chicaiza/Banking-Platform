-- multientidad: una-vez
/* NOT-I04.1 y NOT-I04.2 (#848, #849) · Retira las tablas solo si no hay alertas ni reglas ya configuradas. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;

BEGIN TRANSACTION;
-- Sin sus predicados se ven las filas de todas las entidades; si hay alguna, todo se revierte.
IF EXISTS (SELECT 1 FROM sys.security_predicates
           WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones')
             AND target_object_id = OBJECT_ID(N'Notificaciones.AlertaNegocioHistorial'))
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Notificaciones
        DROP FILTER PREDICATE ON Notificaciones.AlertaNegocioHistorial,
        DROP BLOCK PREDICATE ON Notificaciones.AlertaNegocioHistorial;');
IF EXISTS (SELECT 1 FROM sys.security_predicates
           WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones')
             AND target_object_id = OBJECT_ID(N'Notificaciones.AlertaNegocio'))
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Notificaciones
        DROP FILTER PREDICATE ON Notificaciones.AlertaNegocio,
        DROP BLOCK PREDICATE ON Notificaciones.AlertaNegocio;');
IF EXISTS (SELECT 1 FROM sys.security_predicates
           WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones')
             AND target_object_id = OBJECT_ID(N'Notificaciones.ReglaNegocio'))
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Notificaciones
        DROP FILTER PREDICATE ON Notificaciones.ReglaNegocio,
        DROP BLOCK PREDICATE ON Notificaciones.ReglaNegocio;');
-- Los IF van anidados: en una sola condición SQL Server exige que la tabla exista.
IF OBJECT_ID(N'Notificaciones.AlertaNegocio', N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Notificaciones.AlertaNegocio WITH (TABLOCKX, HOLDLOCK))
        THROW 57952, N'No se pueden descartar alertas registradas.', 1;
IF OBJECT_ID(N'Notificaciones.ReglaNegocio', N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Notificaciones.ReglaNegocio WITH (TABLOCKX, HOLDLOCK) WHERE Version > 1)
        THROW 57952, N'No se pueden descartar reglas configuradas.', 1;
-- Sin alertas no hay historial: su clave foranea lo exige
DROP TABLE IF EXISTS Notificaciones.AlertaNegocioHistorial;
DROP TABLE IF EXISTS Notificaciones.AlertaNegocio;
DROP TABLE IF EXISTS Notificaciones.ReglaNegocio;
COMMIT TRANSACTION;
