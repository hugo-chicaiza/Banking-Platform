/* Multientidad: quita CK_Entidad_UnaFila de Organizacion.Entidad para permitir varias
   entidades. Repetible. */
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

IF OBJECT_ID(N'Organizacion.Entidad', N'U') IS NULL
    THROW 57950, N'Falta Organizacion.Entidad.', 1;

IF EXISTS (
    SELECT 1
    FROM sys.check_constraints
    WHERE parent_object_id = OBJECT_ID(N'Organizacion.Entidad')
      AND name = N'CK_Entidad_UnaFila'
)
    ALTER TABLE Organizacion.Entidad DROP CONSTRAINT CK_Entidad_UnaFila;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
