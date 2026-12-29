-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57960, N'Confirme CooperativaDB como destino del catálogo geográfico.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID(N'Catalogo.Parroquia', N'U') IS NOT NULL
        IF EXISTS (SELECT 1 FROM Catalogo.Parroquia WITH (TABLOCKX, HOLDLOCK))
            THROW 57962, N'La reversión eliminaría parroquias publicadas.', 1;
    IF OBJECT_ID(N'Catalogo.Canton', N'U') IS NOT NULL
        IF EXISTS (SELECT 1 FROM Catalogo.Canton WITH (TABLOCKX, HOLDLOCK))
            THROW 57962, N'La reversión eliminaría cantones publicados.', 1;
    DROP TABLE IF EXISTS Catalogo.Parroquia, Catalogo.Canton;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
