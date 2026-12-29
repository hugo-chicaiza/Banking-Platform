-- multientidad: una-vez
/* NOT-I03.1 (#844) · Retira la tabla solo si no guarda evidencia. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;

BEGIN TRANSACTION;
-- Sin sus predicados se ven las filas de todas las entidades; si hay alguna, todo se revierte.
IF EXISTS (SELECT 1 FROM sys.security_predicates
           WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones')
             AND target_object_id = OBJECT_ID(N'Notificaciones.EnvioContactoAnterior'))
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Notificaciones
        DROP FILTER PREDICATE ON Notificaciones.EnvioContactoAnterior,
        DROP BLOCK PREDICATE ON Notificaciones.EnvioContactoAnterior;');
-- El IF va anidado: en una sola condición SQL Server exige que la tabla exista.
IF OBJECT_ID(N'Notificaciones.EnvioContactoAnterior', N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Notificaciones.EnvioContactoAnterior WITH (TABLOCKX, HOLDLOCK))
        THROW 57952, N'No se pueden descartar avisos registrados.', 1;
DROP TABLE IF EXISTS Notificaciones.EnvioContactoAnterior;
COMMIT TRANSACTION;
