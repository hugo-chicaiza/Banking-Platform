SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58270, 'Confirme la base destino de la numeración E7-01.', 1;

BEGIN TRANSACTION;
DROP INDEX IF EXISTS IX_E701_Transaccion_RRN ON Transacciones.Transaccion;
DROP INDEX IF EXISTS IX_E701_Transaccion_FechaSistema_Secuencial ON Transacciones.Transaccion;
COMMIT;
