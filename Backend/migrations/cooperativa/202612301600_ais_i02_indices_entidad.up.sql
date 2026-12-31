/* AIS-I02.4: los índices de numeración empiezan por la entidad. No cambian unicidad. */
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58270, 'Confirme la base destino de los índices por entidad.', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes AS i
    JOIN sys.index_columns AS k ON k.object_id=i.object_id AND k.index_id=i.index_id
        AND k.key_ordinal=1
    JOIN sys.columns AS c ON c.object_id=k.object_id AND c.column_id=k.column_id
    WHERE i.object_id=OBJECT_ID(N'Transacciones.Transaccion')
      AND i.name=N'IX_E701_Transaccion_FechaSistema_Secuencial' AND c.name=N'IdEntidad'
)
BEGIN
    DROP INDEX IF EXISTS IX_E701_Transaccion_FechaSistema_Secuencial ON Transacciones.Transaccion;
    CREATE INDEX IX_E701_Transaccion_FechaSistema_Secuencial
        ON Transacciones.Transaccion(IdEntidad, FechaSistema, Secuencial) INCLUDE(STAN);
END;

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes AS i
    JOIN sys.index_columns AS k ON k.object_id=i.object_id AND k.index_id=i.index_id
        AND k.key_ordinal=1
    JOIN sys.columns AS c ON c.object_id=k.object_id AND c.column_id=k.column_id
    WHERE i.object_id=OBJECT_ID(N'Transacciones.Transaccion')
      AND i.name=N'IX_E701_Transaccion_RRN' AND c.name=N'IdEntidad'
)
BEGIN
    DROP INDEX IF EXISTS IX_E701_Transaccion_RRN ON Transacciones.Transaccion;
    CREATE INDEX IX_E701_Transaccion_RRN
        ON Transacciones.Transaccion(IdEntidad, RRN) WHERE RRN IS NOT NULL;
END;
COMMIT;
