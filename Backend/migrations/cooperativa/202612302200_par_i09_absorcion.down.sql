-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Sistema.Absorcion', N'U') IS NOT NULL
BEGIN
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Sistema
        DROP FILTER PREDICATE ON Sistema.Absorcion,
        DROP BLOCK PREDICATE ON Sistema.Absorcion,
        DROP FILTER PREDICATE ON Sistema.AbsorcionEquivalencia,
        DROP BLOCK PREDICATE ON Sistema.AbsorcionEquivalencia,
        DROP FILTER PREDICATE ON Sistema.AbsorcionNumero,
        DROP BLOCK PREDICATE ON Sistema.AbsorcionNumero,
        DROP FILTER PREDICATE ON Sistema.AbsorcionCuadre,
        DROP BLOCK PREDICATE ON Sistema.AbsorcionCuadre;');
    -- Sin predicados se ven las filas de todas las entidades; si hay alguna, se deshace
    IF EXISTS (SELECT 1 FROM Sistema.Absorcion)
        THROW 57954, N'Hay absorciones registradas: no se retiran las tablas.', 1;
    DROP TABLE Sistema.AbsorcionCuadre, Sistema.AbsorcionNumero,
        Sistema.AbsorcionEquivalencia, Sistema.Absorcion;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
