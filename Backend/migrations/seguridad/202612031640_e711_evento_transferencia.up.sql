SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57901, N'Confirme la base destino del evento E7-11.', 1;

IF NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WHERE CodigoEvento='CAJ_TRANSFERENCIA')
    INSERT Auditoria.TipoEvento (CodigoEvento,Modulo,Severidad,EnTransaccion)
    VALUES ('CAJ_TRANSFERENCIA','caja','Sensible',1);
