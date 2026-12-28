-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57964, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID(N'Catalogo.ImportacionGeografia', N'U') IS NOT NULL
    BEGIN
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Catalogo
            DROP FILTER PREDICATE ON Catalogo.ImportacionGeografia,
            DROP BLOCK PREDICATE ON Catalogo.ImportacionGeografia;');
        IF EXISTS (SELECT 1 FROM Catalogo.ImportacionGeografia WITH (TABLOCKX, HOLDLOCK))
            THROW 57966, N'La reversión eliminaría el historial de cargas.', 1;
        DROP TABLE Catalogo.ImportacionGeografia;
    END;
    IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    BEGIN
        REVOKE INSERT ON OBJECT::Catalogo.Canton FROM multientidad_aplicacion;
        REVOKE UPDATE ON OBJECT::Catalogo.Canton (VigenciaHasta) FROM multientidad_aplicacion;
        REVOKE INSERT ON OBJECT::Catalogo.Parroquia FROM multientidad_aplicacion;
    END;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
