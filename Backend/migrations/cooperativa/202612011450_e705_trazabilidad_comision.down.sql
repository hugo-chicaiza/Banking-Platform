SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57350, 'Confirme la base destino de E7-05.', 1;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Transacciones.TransaccionComision', N'IdExoneracion') IS NOT NULL
   AND COL_LENGTH(N'Transacciones.TransaccionComision', N'IdTransaccionCobro') IS NOT NULL
BEGIN
    EXEC(N'IF EXISTS (
        SELECT 1 FROM Transacciones.TransaccionComision WITH (TABLOCKX, HOLDLOCK)
        WHERE IdExoneracion IS NOT NULL OR IdTransaccionCobro IS NOT NULL
    ) THROW 57351, ''La reversión perdería evidencia de comisiones.'', 1;');
    DROP INDEX IF EXISTS UX_E705_Cobro ON Transacciones.TransaccionComision;
    ALTER TABLE Transacciones.TransaccionComision DROP CONSTRAINT IF EXISTS
        CK_E705_CobroSeparado, FK_E705_Cobro, FK_E705_Regla;
    ALTER TABLE Transacciones.TransaccionComision DROP COLUMN IdExoneracion, IdTransaccionCobro;
END;
ALTER TABLE Transacciones.ExoneracionComision DROP CONSTRAINT IF EXISTS UQ_E705_ExoneracionComision;
ALTER TABLE Transacciones.Transaccion DROP CONSTRAINT IF EXISTS UQ_E705_TransaccionRelacionada;
COMMIT;
