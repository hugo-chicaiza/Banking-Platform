SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 OR DB_NAME()<>N'CooperativaDB'
    THROW 57942,'Confirme CooperativaDB antes de modificar Caja.CajaFisica.',1;
BEGIN TRANSACTION;
-- Las cajas anteriores conservan NULL. El DEFAULT solo se aplica a altas posteriores.
IF COL_LENGTH('Caja.CajaFisica','RequiereLimiteApertura') IS NULL
    ALTER TABLE Caja.CajaFisica ADD RequiereLimiteApertura bit NULL
        CONSTRAINT DF_CajaFisica_RequiereLimiteApertura DEFAULT (1);
COMMIT TRANSACTION;
