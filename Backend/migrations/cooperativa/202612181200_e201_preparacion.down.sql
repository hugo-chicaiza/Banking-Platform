SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 56423, 'Confirme la base destino.', 1;
IF DATABASE_PRINCIPAL_ID('E201_ServicioWorkOS') IS NULL RETURN;
BEGIN TRANSACTION;
DROP PROCEDURE IF EXISTS E201.usp_ContextoPreparacion;
REVOKE EXECUTE ON Contabilidad.usp_GenerarNumeroAsiento FROM E201_ServicioWorkOS;
COMMIT;
