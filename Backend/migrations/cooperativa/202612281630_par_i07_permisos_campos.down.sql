-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57963, N'Confirme CooperativaDB antes de retirar permisos de campos.', 1;
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID(N'Parametros.CampoAdicional',N'U') IS NOT NULL
        REVOKE SELECT, INSERT ON OBJECT::Parametros.CampoAdicional FROM multientidad_aplicacion;
    IF OBJECT_ID(N'Parametros.CampoRol',N'U') IS NOT NULL
        REVOKE SELECT, INSERT ON OBJECT::Parametros.CampoRol FROM multientidad_aplicacion;
    IF OBJECT_ID(N'Parametros.CampoValor',N'U') IS NOT NULL
        REVOKE SELECT, INSERT, UPDATE, DELETE ON OBJECT::Parametros.CampoValor FROM multientidad_aplicacion;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
