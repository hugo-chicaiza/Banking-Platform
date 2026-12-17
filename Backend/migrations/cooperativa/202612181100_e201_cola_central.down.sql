SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 56423,'Confirme la base destino.',1;
-- Retirada segura. No reabrir los canales anteriores ni borrar evidencia.
IF OBJECT_ID('E201.ConsumoE008') IS NULL RETURN;
BEGIN TRANSACTION;
REVOKE EXECUTE ON E201.usp_ConsumirE008 FROM E201_ServicioWorkOS;
REVOKE EXECUTE ON E201.usp_VersionE008 FROM E201_ServicioWorkOS;
REVOKE EXECUTE ON E201.usp_ComprobanteE008 FROM E201_ServicioWorkOS;
REVOKE EXECUTE ON E201.usp_PlanWorkOSAuditado FROM E201_ServicioWorkOS;
COMMIT;
