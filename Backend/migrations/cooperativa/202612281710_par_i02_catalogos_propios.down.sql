-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 57971, N'Confirme CooperativaDB como destino.', 1;
BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID(N'Catalogo.DefinicionEntidad',N'U') IS NOT NULL
        AND OBJECT_ID(N'Catalogo.ValorEntidad',N'U') IS NOT NULL
    BEGIN
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Catalogo
            DROP FILTER PREDICATE ON Catalogo.DefinicionEntidad,
            DROP BLOCK PREDICATE ON Catalogo.DefinicionEntidad,
            DROP FILTER PREDICATE ON Catalogo.ValorEntidad,
            DROP BLOCK PREDICATE ON Catalogo.ValorEntidad;');
        IF EXISTS (SELECT 1 FROM Catalogo.DefinicionEntidad WITH (TABLOCKX,HOLDLOCK))
            OR EXISTS (SELECT 1 FROM Catalogo.ValorEntidad WITH (TABLOCKX,HOLDLOCK))
            THROW 57973, N'La reversión eliminaría el historial de catálogos propios.', 1;
        DROP TABLE Catalogo.ValorEntidad, Catalogo.DefinicionEntidad;
    END;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
