-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino de la reversión de SEG-I01.', 1;
IF DATABASE_PRINCIPAL_ID(N'auditoria_solo_anexar') IS NULL RETURN;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM sys.database_role_members
    WHERE role_principal_id = DATABASE_PRINCIPAL_ID(N'auditoria_solo_anexar')
      AND member_principal_id = DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion')
)
    ALTER ROLE auditoria_solo_anexar DROP MEMBER multientidad_aplicacion;
DROP ROLE auditoria_solo_anexar;
DROP PROCEDURE IF EXISTS Auditoria.usp_ArchivarLote;
COMMIT TRANSACTION;
