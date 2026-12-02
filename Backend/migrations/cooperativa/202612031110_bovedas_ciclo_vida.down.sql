SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57726, 'Confirme CooperativaDB antes de revertir estados de bóvedas.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Boveda.Boveda WITH (UPDLOCK, HOLDLOCK) WHERE Estado = 'E')
    THROW 57726, 'Existen bóvedas eliminadas y se conserva su estado.', 1;
ALTER TABLE Boveda.Boveda DROP CONSTRAINT CK_Boveda_Estado;
ALTER TABLE Boveda.Boveda WITH CHECK ADD CONSTRAINT CK_Boveda_Estado
    CHECK (Estado IN ('A', 'I'));
COMMIT TRANSACTION;
