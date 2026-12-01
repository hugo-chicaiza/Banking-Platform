SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57723, 'Confirme SeguridadDB antes de registrar el evento de baja de tarjetas.', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoEvento = 'TAR_ANULADA_BAJA_CLIENTE'
)
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('TAR_ANULADA_BAJA_CLIENTE', 'tarjetas', 'Sensible', 1);
COMMIT TRANSACTION;
