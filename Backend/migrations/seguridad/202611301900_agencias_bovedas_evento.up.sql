SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57351, 'Confirme la base destino de auditoria.', 1;

IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoEvento = 'ORG_BOVEDA_CREADA'
)
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('ORG_BOVEDA_CREADA', 'organizacion', 'Sensible', 1);
