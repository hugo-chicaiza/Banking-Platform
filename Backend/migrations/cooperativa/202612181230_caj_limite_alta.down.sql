SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 OR DB_NAME()<>N'CooperativaDB'
    THROW 57942,'Confirme CooperativaDB antes de modificar Caja.CajaFisica.',1;
BEGIN TRANSACTION;
IF COL_LENGTH('Caja.CajaFisica','RequiereLimiteApertura') IS NOT NULL
BEGIN
    EXEC(N'IF EXISTS (SELECT 1 FROM Caja.CajaFisica WHERE RequiereLimiteApertura=1)
        THROW 57942,''Hay altas que requieren conservar el control de apertura.'',1;');
    ALTER TABLE Caja.CajaFisica DROP CONSTRAINT DF_CajaFisica_RequiereLimiteApertura;
    ALTER TABLE Caja.CajaFisica DROP COLUMN RequiereLimiteApertura;
END;
COMMIT TRANSACTION;
