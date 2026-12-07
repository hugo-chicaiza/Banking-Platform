SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57684, 'Confirme CooperativaDB para reverso de E9-08.', 1;
IF COL_LENGTH(N'Credito.CreditoCuota', N'IdCredito') IS NULL
    THROW 57684, 'Falta la estructura base de E9-08.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.CK_E908_CreditoCuota_Estado', N'C') IS NULL
BEGIN
    ALTER TABLE Credito.CreditoCuota DROP CONSTRAINT CK_CreditoCuota_Estado;
    ALTER TABLE Credito.CreditoCuota WITH CHECK ADD CONSTRAINT CK_E908_CreditoCuota_Estado
        CHECK (Estado IN ('PAGADA','PENDIENTE','VENCIDA','CANCELADA'));
END;
COMMIT TRANSACTION;
