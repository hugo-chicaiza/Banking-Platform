-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Sistema.AbsorcionCarga', N'U') IS NOT NULL
BEGIN
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Sistema
        DROP FILTER PREDICATE ON Sistema.AbsorcionCarga,
        DROP BLOCK PREDICATE ON Sistema.AbsorcionCarga;');
    -- Sin predicados se ven las filas de todas las entidades; si hay alguna, se deshace
    IF EXISTS (SELECT 1 FROM Sistema.AbsorcionCarga)
        THROW 57954, N'Hay anexos cargados: no se retira la tabla.', 1;
    DROP TABLE Sistema.AbsorcionCarga;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
