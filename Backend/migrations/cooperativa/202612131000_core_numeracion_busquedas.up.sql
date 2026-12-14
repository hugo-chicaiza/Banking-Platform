/* E7-01: índices de búsqueda. No cambian unicidad, formato ni ámbito. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58270, 'Confirme la base destino de la numeración E7-01.', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Transacciones.Transaccion')
      AND name=N'IX_E701_Transaccion_FechaSistema_Secuencial'
)
    CREATE INDEX IX_E701_Transaccion_FechaSistema_Secuencial
        ON Transacciones.Transaccion(FechaSistema, Secuencial) INCLUDE(STAN);

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Transacciones.Transaccion')
      AND name=N'IX_E701_Transaccion_RRN'
)
    CREATE INDEX IX_E701_Transaccion_RRN
        ON Transacciones.Transaccion(RRN) WHERE RRN IS NOT NULL;
COMMIT;
