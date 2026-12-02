/* E7-01 · Clave de idempotencia de operaciones de dinero, común a todos los canales.
   - varchar(64): cabe el registroUnico de ventanilla (12) y una Idempotency-Key UUID de
     otros canales sin cambiar el contrato vigente.
   - Única por canal: dos canales pueden generar la misma clave sin colisionar.
   - La huella del contenido y el resultado viven en ReintentoVentanilla (202612010900).
   Reemplaza la versión preliminar 'idempotencia_ventanilla' (char(12), única global), que
   solo se aplicó en laboratorios locales; si existe, se migra su contenido. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57444, 'Confirme la base destino de la idempotencia de E7-01.', 1;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Transacciones.Transaccion', N'ClaveIdempotencia') IS NULL
    ALTER TABLE Transacciones.Transaccion ADD ClaveIdempotencia varchar(64) NULL;
COMMIT;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Transacciones.Transaccion', N'ClaveIdempotenciaVentanilla') IS NOT NULL
BEGIN
    EXEC(N'UPDATE Transacciones.Transaccion WITH (TABLOCKX)
           SET ClaveIdempotencia = RTRIM(ClaveIdempotenciaVentanilla)
           WHERE ClaveIdempotenciaVentanilla IS NOT NULL AND ClaveIdempotencia IS NULL;');
    DROP INDEX IF EXISTS UX_Transaccion_IdempotenciaVentanilla ON Transacciones.Transaccion;
    ALTER TABLE Transacciones.Transaccion DROP COLUMN ClaveIdempotenciaVentanilla;
END;
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID(N'Transacciones.Transaccion')
      AND name = N'UX_Transaccion_IdempotenciaCanal'
)
    EXEC(N'CREATE UNIQUE INDEX UX_Transaccion_IdempotenciaCanal
           ON Transacciones.Transaccion (IdCanal, ClaveIdempotencia)
           WHERE ClaveIdempotencia IS NOT NULL;');
COMMIT;
