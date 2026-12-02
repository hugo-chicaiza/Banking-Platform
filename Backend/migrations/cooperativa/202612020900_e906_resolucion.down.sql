SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57664,'Confirme CooperativaDB para revertir E9-06.',1;
BEGIN TRANSACTION;
IF EXISTS(SELECT 1 FROM Credito.CreditoAprobacion)
 OR EXISTS(SELECT 1 FROM Credito.CreditoPlanDocumento)
 OR EXISTS(SELECT 1 FROM Credito.CreditoPlanPendiente)
 OR EXISTS(SELECT 1 FROM Credito.CreditoCondicionesAprobacion)
 OR EXISTS(SELECT 1 FROM Credito.CreditoSolicitud WHERE InicioVigenciaAprobacion IS NOT NULL)
    THROW 57664,'Hay datos e historial E9-06; conserve el esquema.',1;
DROP TABLE Credito.CreditoPlanPendiente;
DROP TABLE Credito.CreditoPlanDocumento;
DROP TABLE Credito.CreditoCondicionesAprobacion;
DROP TABLE Credito.CreditoAprobacion;
ALTER TABLE Credito.CreditoSolicitud DROP COLUMN InicioVigenciaAprobacion;
COMMIT TRANSACTION;
