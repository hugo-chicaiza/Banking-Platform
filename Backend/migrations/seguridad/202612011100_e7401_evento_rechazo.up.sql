SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57207,'Falta confirmar la base destino de la migracion.',1;
IF NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WHERE CodigoEvento='TRX_RECHAZADA')
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('TRX_RECHAZADA', 'caja', 'Sensible', 1);
