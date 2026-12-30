-- multientidad: una-vez
/* NOT-I02.1 (#840) · Retira plantillas y preferencias solo si no guardan datos. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 59100, N'Confirme la base destino.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM sys.security_predicates
           WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones')
             AND target_object_id = OBJECT_ID(N'Notificaciones.Plantilla'))
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Notificaciones
        DROP FILTER PREDICATE ON Notificaciones.Plantilla,
        DROP BLOCK PREDICATE ON Notificaciones.Plantilla,
        DROP FILTER PREDICATE ON Notificaciones.PlantillaVersion,
        DROP BLOCK PREDICATE ON Notificaciones.PlantillaVersion,
        DROP FILTER PREDICATE ON Notificaciones.PlantillaAdjunto,
        DROP BLOCK PREDICATE ON Notificaciones.PlantillaAdjunto,
        DROP FILTER PREDICATE ON Notificaciones.EnvioComposicion,
        DROP BLOCK PREDICATE ON Notificaciones.EnvioComposicion,
        DROP FILTER PREDICATE ON Notificaciones.EnvioContenido,
        DROP BLOCK PREDICATE ON Notificaciones.EnvioContenido,
        DROP FILTER PREDICATE ON Notificaciones.PreferenciaAviso,
        DROP BLOCK PREDICATE ON Notificaciones.PreferenciaAviso,
        DROP FILTER PREDICATE ON Notificaciones.Suscripcion,
        DROP BLOCK PREDICATE ON Notificaciones.Suscripcion;');
-- Sin la política se ven las filas de todas las entidades; si hay alguna, todo se revierte.
IF OBJECT_ID(N'Notificaciones.Plantilla', N'U') IS NOT NULL
    EXEC(N'IF EXISTS (SELECT 1 FROM Notificaciones.Plantilla WITH (TABLOCKX, HOLDLOCK))
              OR EXISTS (SELECT 1 FROM Notificaciones.EnvioComposicion WITH (TABLOCKX, HOLDLOCK))
              OR EXISTS (SELECT 1 FROM Notificaciones.PreferenciaAviso WITH (TABLOCKX, HOLDLOCK))
              OR EXISTS (SELECT 1 FROM Notificaciones.Suscripcion WITH (TABLOCKX, HOLDLOCK))
        THROW 59103, N''No se pueden descartar plantillas o preferencias registradas.'', 1;');
DROP TABLE IF EXISTS Notificaciones.EnvioContenido;
DROP TABLE IF EXISTS Notificaciones.EnvioComposicion;
DROP TABLE IF EXISTS Notificaciones.PlantillaAdjunto;
DROP TABLE IF EXISTS Notificaciones.PlantillaVersion;
DROP TABLE IF EXISTS Notificaciones.Plantilla;
DROP TABLE IF EXISTS Notificaciones.PreferenciaAviso;
DROP TABLE IF EXISTS Notificaciones.Suscripcion;
COMMIT TRANSACTION;
