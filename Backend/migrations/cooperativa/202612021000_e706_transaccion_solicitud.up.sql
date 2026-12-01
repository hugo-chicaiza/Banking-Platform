SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF COL_LENGTH(N'Transacciones.Transaccion',N'IdSolicitud') IS NULL
    ALTER TABLE Transacciones.Transaccion ADD IdSolicitud bigint NULL;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Transacciones.Transaccion')
               AND name=N'UX_E706_TransaccionSolicitud')
    EXEC(N'CREATE UNIQUE INDEX UX_E706_TransaccionSolicitud ON Transacciones.Transaccion(IdSolicitud)
           WHERE IdSolicitud IS NOT NULL;');
COMMIT;
