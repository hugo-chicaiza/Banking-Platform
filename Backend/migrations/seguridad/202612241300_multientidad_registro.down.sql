/* Reversion del registro de entidades de SeguridadDB. Se niega si tiene algo mas que la
   fila inicial sin organizacion. */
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

IF OBJECT_ID(N'Organizacion.Entidad', N'U') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM Organizacion.Entidad
            WHERE IdEntidad <> 1 OR IdOrganizacionWorkOS IS NOT NULL)
        THROW 57952, N''El registro de entidades tiene datos; respaldelos antes de revertir.'', 1;';
    DROP TABLE Organizacion.Entidad;
END;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
