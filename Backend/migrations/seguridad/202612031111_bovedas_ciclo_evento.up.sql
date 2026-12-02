SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57725, 'Confirme SeguridadDB antes de registrar el evento de estado de bóvedas.', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoEvento = 'ORG_BOVEDA_EDITADA'
)
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('ORG_BOVEDA_EDITADA', 'organizacion', 'Sensible', 1);
COMMIT TRANSACTION;
