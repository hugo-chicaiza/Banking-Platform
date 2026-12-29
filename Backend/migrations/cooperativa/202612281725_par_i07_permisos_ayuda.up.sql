-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57967, N'Confirme CooperativaDB antes de aplicar los permisos de personalización.', 1;
IF OBJECT_ID(N'Parametros.Etiqueta',N'U') IS NULL OR OBJECT_ID(N'Parametros.Ayuda',N'U') IS NULL
    THROW 57967, N'Aplique primero 202612281310 de personalización.', 1;
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NULL
    THROW 57967, N'No existe el rol oficial multientidad_aplicacion.', 1;
IF (SELECT COUNT(*) FROM sys.security_predicates AS predicado
    INNER JOIN sys.security_policies AS politica ON politica.object_id=predicado.object_id
    WHERE politica.object_id=OBJECT_ID(N'Aislamiento.Entidad_Parametros') AND politica.is_enabled=1
      AND predicado.target_object_id IN (OBJECT_ID(N'Parametros.Etiqueta'),OBJECT_ID(N'Parametros.Ayuda'))
      AND predicado.operation IS NULL AND predicado.predicate_type_desc IN ('FILTER','BLOCK')) <> 4
    THROW 57967, N'Etiqueta y Ayuda deben tener filtro y bloqueo de entidad activos.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Parametros.Etiqueta TO multientidad_aplicacion;
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Parametros.Ayuda TO multientidad_aplicacion;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
