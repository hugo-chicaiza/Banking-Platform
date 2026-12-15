/* Reversa del estado retirado: falla si algún terminal está retirado. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57632,'Falta confirmar la base destino del estado retirado.',1;
IF EXISTS (SELECT 1 FROM ATM.ATM WHERE Estado='R')
    THROW 57633,'Hay terminales retirados; no se puede quitar el estado R.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'ATM.CK_ATM_Estado',N'C') IS NOT NULL
    ALTER TABLE ATM.ATM DROP CONSTRAINT CK_ATM_Estado;
ALTER TABLE ATM.ATM ADD CONSTRAINT CK_ATM_Estado CHECK (Estado IN ('A','I','M'));
COMMIT TRANSACTION;
