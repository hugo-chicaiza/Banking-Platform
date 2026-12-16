/* E10-02 · Estado R (retirado) en ATM.ATM: el CHECK admitía solo A, I y M (CooperativaDB).
   Repetible. Reversión: .down.sql. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57632,'Falta confirmar la base destino del estado retirado.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57632,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'ATM.CK_ATM_Estado',N'C') IS NOT NULL
   AND EXISTS (SELECT 1 FROM sys.check_constraints WHERE name=N'CK_ATM_Estado'
               AND parent_object_id=OBJECT_ID(N'ATM.ATM') AND definition NOT LIKE N'%''R''%')
    ALTER TABLE ATM.ATM DROP CONSTRAINT CK_ATM_Estado;
IF OBJECT_ID(N'ATM.CK_ATM_Estado',N'C') IS NULL
    ALTER TABLE ATM.ATM ADD CONSTRAINT CK_ATM_Estado CHECK (Estado IN ('A','I','M','R'));
COMMIT TRANSACTION;
