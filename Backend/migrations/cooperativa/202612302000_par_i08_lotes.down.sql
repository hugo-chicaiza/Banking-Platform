-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Sistema.ArchivoDefinicion', N'U') IS NOT NULL
BEGIN
    DROP SECURITY POLICY IF EXISTS Aislamiento.Entidad_Sistema;
    -- Sin política se ven las filas de todas las entidades; si hay alguna, se deshace
    IF EXISTS (SELECT 1 FROM Sistema.ArchivoDefinicion)
        THROW 57954, N'Hay definiciones de archivo: no se retiran las tablas.', 1;
    DROP TABLE Sistema.LoteFila, Sistema.Lote, Sistema.ArchivoProgramacion, Sistema.ArchivoDefinicion;
END;
IF SCHEMA_ID(N'Sistema') IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM sys.objects WHERE schema_id = SCHEMA_ID(N'Sistema'))
    DROP SCHEMA Sistema;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
