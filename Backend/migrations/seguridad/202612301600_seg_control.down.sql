-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58070, N'Confirme SeguridadDB como destino de SEG-I03.', 1;
IF COL_LENGTH(N'Seguridad.AccesoFuncionRol', N'IdEntidad') IS NULL
   OR COL_LENGTH(N'Seguridad.PestanaRol', N'IdEntidad') IS NULL
   OR NOT EXISTS (
       SELECT 1 FROM sys.security_policies
       WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Seguridad') AND is_enabled = 1
   )
    THROW 58071, N'Complete el aislamiento multientidad de SeguridadDB antes de SEG-I03.', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF OBJECT_ID('Seguridad.RevisionCritica') IS NOT NULL
 BEGIN
 IF EXISTS(SELECT 1 FROM sys.partitions WHERE object_id=OBJECT_ID('Seguridad.RevisionCritica') AND index_id IN (0,1) AND rows>0)
 THROW 58072,'Conserve la evidencia antes de revertir.',1;
 EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad DROP FILTER PREDICATE ON Seguridad.RevisionCritica, DROP BLOCK PREDICATE ON Seguridad.RevisionCritica;');
 DROP TABLE Seguridad.RevisionCritica;
 END;
IF OBJECT_ID('Seguridad.EntregaSiem') IS NOT NULL
 BEGIN
 IF EXISTS(SELECT 1 FROM sys.partitions WHERE object_id=OBJECT_ID('Seguridad.EntregaSiem') AND index_id IN (0,1) AND rows>0)
 THROW 58072,'Conserve la evidencia antes de revertir.',1;
 EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad DROP FILTER PREDICATE ON Seguridad.EntregaSiem, DROP BLOCK PREDICATE ON Seguridad.EntregaSiem;');
 DROP TABLE Seguridad.EntregaSiem;
 END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
 THROW;
END CATCH;
