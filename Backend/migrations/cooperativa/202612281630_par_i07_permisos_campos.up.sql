-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57963, N'Confirme CooperativaDB antes de aplicar los permisos de campos.', 1;
IF OBJECT_ID(N'Parametros.CampoAdicional',N'U') IS NULL
    OR OBJECT_ID(N'Parametros.CampoRol',N'U') IS NULL
    OR OBJECT_ID(N'Parametros.CampoValor',N'U') IS NULL
    THROW 57963, N'Aplique primero 202612281310 de personalización.', 1;
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NULL
    THROW 57963, N'No existe el rol oficial multientidad_aplicacion.', 1;
IF NOT EXISTS (
    SELECT 1 FROM sys.security_policies
    WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Parametros') AND is_enabled=1
)
    THROW 57963, N'La política de Parametros debe estar activa.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    GRANT SELECT, INSERT ON OBJECT::Parametros.CampoAdicional TO multientidad_aplicacion;
    GRANT SELECT, INSERT ON OBJECT::Parametros.CampoRol TO multientidad_aplicacion;
    GRANT SELECT, INSERT, UPDATE, DELETE ON OBJECT::Parametros.CampoValor TO multientidad_aplicacion;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
