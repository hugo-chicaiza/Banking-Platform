/* Solo fuera de producción. Se niega si hay claves de idempotencia registradas. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57462, 'Confirme la base destino de la reversion.', 1;
BEGIN TRANSACTION;
IF COL_LENGTH(N'Transacciones.Transaccion', N'ClaveIdempotencia') IS NOT NULL
   AND TYPE_NAME((SELECT user_type_id FROM sys.columns
                  WHERE object_id = OBJECT_ID(N'Transacciones.Transaccion')
                    AND name = N'ClaveIdempotencia')) = N'varchar'
BEGIN
    EXEC(N'IF EXISTS (SELECT 1 FROM Transacciones.Transaccion WITH (TABLOCKX, HOLDLOCK)
                      WHERE ClaveIdempotencia IS NOT NULL)
        THROW 57463, ''La reversión perdería claves de idempotencia.'', 1;');
    DROP INDEX IF EXISTS UX_Transaccion_IdempotenciaCanal ON Transacciones.Transaccion;
    ALTER TABLE Transacciones.Transaccion DROP COLUMN ClaveIdempotencia;
END;
COMMIT;
