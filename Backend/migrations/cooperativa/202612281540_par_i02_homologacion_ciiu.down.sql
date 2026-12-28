-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base de destino de homologaciones CIIU.', 1;
BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Catalogo.HomologacionCiiu', N'U') IS NOT NULL
BEGIN
    DROP SECURITY POLICY IF EXISTS Aislamiento.Entidad_HomologacionCiiu;
    IF EXISTS (SELECT 1 FROM Catalogo.HomologacionCiiu WITH (TABLOCKX, HOLDLOCK))
        THROW 57955, N'No se puede revertir el esquema mientras existan equivalencias registradas.', 1;
    DROP TABLE Catalogo.HomologacionCiiu;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
