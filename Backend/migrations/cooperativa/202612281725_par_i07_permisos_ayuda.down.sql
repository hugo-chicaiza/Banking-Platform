-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57967, N'Confirme CooperativaDB antes de retirar los permisos de personalización.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    BEGIN
        IF OBJECT_ID(N'Parametros.Etiqueta',N'U') IS NOT NULL
            REVOKE SELECT, INSERT, UPDATE ON OBJECT::Parametros.Etiqueta FROM multientidad_aplicacion;
        IF OBJECT_ID(N'Parametros.Ayuda',N'U') IS NOT NULL
            REVOKE SELECT, INSERT, UPDATE ON OBJECT::Parametros.Ayuda FROM multientidad_aplicacion;
    END;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
