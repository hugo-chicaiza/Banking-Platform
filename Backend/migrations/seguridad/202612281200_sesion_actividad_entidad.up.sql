/* Cooperativa de cada sesion, para que el cierre por tiempo use sus limites. Las filas
   existentes quedan en la 1. La tabla sigue siendo tecnica, sin politica de aislamiento. Repetible. Reversion: .down.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET LOCK_TIMEOUT 10000;
GO
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino (scripts/sql/multientidad/confirmar_base.sql).', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Seguridad.SesionActividad', N'U') IS NULL
    THROW 57950, N'Falta la tabla Seguridad.SesionActividad.', 1;
IF COL_LENGTH(N'Seguridad.SesionActividad', N'IdEntidad') IS NULL
    ALTER TABLE Seguridad.SesionActividad ADD IdEntidad smallint NOT NULL
        CONSTRAINT DF_SesionActividad_IdEntidad
        DEFAULT (ISNULL(CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), 1));

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
