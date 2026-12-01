SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57351, 'Confirme la base destino de auditoria.', 1;

DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento = 'ORG_BOVEDA_CREADA';
