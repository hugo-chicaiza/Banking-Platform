SET XACT_ABORT ON;
BEGIN TRANSACTION;
DROP INDEX IF EXISTS UX_Transaccion_IdempotenciaVentanilla ON Transacciones.Transaccion;
IF COL_LENGTH(N'Transacciones.Transaccion', N'ClaveIdempotenciaVentanilla') IS NOT NULL
    ALTER TABLE Transacciones.Transaccion DROP COLUMN ClaveIdempotenciaVentanilla;
COMMIT;
