/* E7-01 · Evento TRX_OPERACION de las operaciones de dinero de procesos internos (canal SIS).
   Se encola en la misma transacción de la operación (EnTransaccion = 1). Idempotente. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57208, 'Confirme SeguridadDB antes de registrar TRX_OPERACION.', 1;
IF NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
               WHERE CodigoEvento = 'TRX_OPERACION')
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('TRX_OPERACION', 'transacciones', 'Sensible', 1);
