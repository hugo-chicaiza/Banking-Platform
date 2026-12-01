SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF COL_LENGTH(N'Transacciones.Transaccion', N'ClaveIdempotenciaVentanilla') IS NULL
    ALTER TABLE Transacciones.Transaccion ADD ClaveIdempotenciaVentanilla char(12) NULL;
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID(N'Transacciones.Transaccion')
      AND name = N'UX_Transaccion_IdempotenciaVentanilla'
)
    EXEC(N'CREATE UNIQUE INDEX UX_Transaccion_IdempotenciaVentanilla
           ON Transacciones.Transaccion (ClaveIdempotenciaVentanilla)
           WHERE ClaveIdempotenciaVentanilla IS NOT NULL;');
COMMIT;
