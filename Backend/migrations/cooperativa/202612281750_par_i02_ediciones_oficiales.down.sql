-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 57974, N'Confirme CooperativaDB como destino.', 1;
BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID(N'Catalogo.ImportacionOficial',N'U') IS NOT NULL
    BEGIN
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Catalogo
            DROP FILTER PREDICATE ON Catalogo.ImportacionOficial,
            DROP BLOCK PREDICATE ON Catalogo.ImportacionOficial;');
        IF EXISTS (SELECT 1 FROM Catalogo.ImportacionOficial WITH (TABLOCKX,HOLDLOCK))
            OR EXISTS (SELECT 1 FROM Catalogo.EdicionOficial WITH (TABLOCKX,HOLDLOCK))
            THROW 57976, N'La reversión eliminaría el historial oficial.', 1;
        DROP TABLE Catalogo.ImportacionOficial, Catalogo.ValorOficial, Catalogo.EdicionOficial;
    END;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
