SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57726, 'Confirme CooperativaDB antes de actualizar estados de bóvedas.', 1;

BEGIN TRANSACTION;
ALTER TABLE Boveda.Boveda DROP CONSTRAINT CK_Boveda_Estado;
ALTER TABLE Boveda.Boveda WITH CHECK ADD CONSTRAINT CK_Boveda_Estado
    CHECK (Estado IN ('A', 'I', 'E'));
COMMIT TRANSACTION;
