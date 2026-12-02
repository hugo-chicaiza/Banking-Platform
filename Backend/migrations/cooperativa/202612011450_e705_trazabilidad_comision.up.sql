SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57350, 'Confirme la base destino de E7-05.', 1;
IF OBJECT_ID(N'Transacciones.ExoneracionComision', N'U') IS NULL
    THROW 57350, 'Falta la estructura de exoneraciones E1-12.', 1;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Transacciones.TransaccionComision', N'IdExoneracion') IS NULL
    ALTER TABLE Transacciones.TransaccionComision ADD IdExoneracion int NULL;
IF COL_LENGTH(N'Transacciones.TransaccionComision', N'IdTransaccionCobro') IS NULL
    ALTER TABLE Transacciones.TransaccionComision ADD IdTransaccionCobro bigint NULL;

IF OBJECT_ID(N'Transacciones.UQ_E705_ExoneracionComision', N'UQ') IS NULL
    ALTER TABLE Transacciones.ExoneracionComision ADD CONSTRAINT UQ_E705_ExoneracionComision
        UNIQUE (IdExoneracion, IdComision);
IF OBJECT_ID(N'Transacciones.FK_E705_Regla', N'F') IS NULL
    ALTER TABLE Transacciones.TransaccionComision ADD CONSTRAINT FK_E705_Regla
        FOREIGN KEY (IdExoneracion, IdComision)
        REFERENCES Transacciones.ExoneracionComision (IdExoneracion, IdComision);
IF OBJECT_ID(N'Transacciones.UQ_E705_TransaccionRelacionada', N'UQ') IS NULL
    ALTER TABLE Transacciones.Transaccion ADD CONSTRAINT UQ_E705_TransaccionRelacionada
        UNIQUE (IdTransaccion, IdTransaccionRelacionada);
IF OBJECT_ID(N'Transacciones.FK_E705_Cobro', N'F') IS NULL
    ALTER TABLE Transacciones.TransaccionComision ADD CONSTRAINT FK_E705_Cobro
        FOREIGN KEY (IdTransaccionCobro, IdTransaccion)
        REFERENCES Transacciones.Transaccion (IdTransaccion, IdTransaccionRelacionada);
IF OBJECT_ID(N'Transacciones.CK_E705_CobroSeparado', N'C') IS NULL
    EXEC(N'ALTER TABLE Transacciones.TransaccionComision ADD CONSTRAINT CK_E705_CobroSeparado
        CHECK (IdTransaccionCobro IS NULL OR (IdTransaccionCobro <> IdTransaccion AND MontoAplicado > 0));');
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'Transacciones.TransaccionComision')
      AND name = N'UX_E705_Cobro'
)
    EXEC(N'CREATE UNIQUE INDEX UX_E705_Cobro ON Transacciones.TransaccionComision (IdTransaccionCobro)
           WHERE IdTransaccionCobro IS NOT NULL;');
COMMIT;
