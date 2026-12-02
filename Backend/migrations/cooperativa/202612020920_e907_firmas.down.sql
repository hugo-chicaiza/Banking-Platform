SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')), N'')<>DB_NAME()
    THROW 57666,'Confirme CooperativaDB para revertir E9-07.',1;
BEGIN TRANSACTION;
IF EXISTS(SELECT 1 FROM Credito.CreditoFirmaSolicitud)
    THROW 57666,'Hay firmas registradas; preserve el historial.',1;
DROP TABLE Credito.CreditoFirmaSolicitud;
COMMIT TRANSACTION;
