/* Solo fuera de producción. También retira las columnas de idempotencia de una versión
   preliminar de esta migración que solo se aplicó en laboratorios locales. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57469, 'Confirme la base destino de la reversion.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.CK_E7401_IdempotenciaContenido', N'C') IS NOT NULL
    ALTER TABLE Transacciones.Transaccion DROP CONSTRAINT CK_E7401_IdempotenciaContenido;
DROP INDEX IF EXISTS UX_E7401_IdempotenciaCanal ON Transacciones.Transaccion;
IF COL_LENGTH(N'Transacciones.Transaccion', N'HashContenido') IS NOT NULL
    ALTER TABLE Transacciones.Transaccion DROP COLUMN HashContenido;
-- Solo la columna preliminar (uniqueidentifier); la vigente es varchar(64) de 202612011300.
IF EXISTS (SELECT 1 FROM sys.columns
           WHERE object_id = OBJECT_ID(N'Transacciones.Transaccion')
             AND name = N'ClaveIdempotencia' AND TYPE_NAME(user_type_id) = N'uniqueidentifier')
    ALTER TABLE Transacciones.Transaccion DROP COLUMN ClaveIdempotencia;
IF COL_LENGTH(N'Transacciones.Transaccion', N'MotivoReverso') IS NOT NULL
    EXEC(N'IF EXISTS (SELECT 1 FROM Transacciones.Transaccion WITH (TABLOCKX, HOLDLOCK)
                      WHERE MotivoReverso IS NOT NULL)
        THROW 57468, ''La reversión perdería motivos de reverso.'', 1;');
IF COL_LENGTH(N'Transacciones.Transaccion', N'MotivoReverso') IS NOT NULL
    ALTER TABLE Transacciones.Transaccion DROP COLUMN MotivoReverso;
IF OBJECT_ID(N'Transacciones.CK_E7401_PrefijoComprobante', N'C') IS NOT NULL
    ALTER TABLE Transacciones.TipoTransaccionCanal DROP CONSTRAINT CK_E7401_PrefijoComprobante;
IF COL_LENGTH(N'Transacciones.TipoTransaccionCanal', N'PrefijoComprobante') IS NOT NULL
    ALTER TABLE Transacciones.TipoTransaccionCanal DROP COLUMN PrefijoComprobante;
IF COL_LENGTH(N'Transacciones.TipoTransaccion', N'RequierePresencia') IS NOT NULL
    ALTER TABLE Transacciones.TipoTransaccion DROP COLUMN RequierePresencia;
IF COL_LENGTH(N'Transacciones.TipoTransaccion', N'EsReversible') IS NOT NULL
    ALTER TABLE Transacciones.TipoTransaccion DROP COLUMN EsReversible;
COMMIT;
