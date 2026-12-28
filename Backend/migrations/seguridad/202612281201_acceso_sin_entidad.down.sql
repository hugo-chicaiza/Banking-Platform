/* Quita Auditoria.AccesoSinEntidad. Se niega si ya tiene registros. Revertir antes el codigo. Repetible. Reversion: .down.sql. */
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
IF OBJECT_ID(N'Auditoria.AccesoSinEntidad', N'U') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM Auditoria.AccesoSinEntidad)
        THROW 57952, N'Auditoria.AccesoSinEntidad tiene registros.', 1;
    DROP TABLE Auditoria.AccesoSinEntidad;
END;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
