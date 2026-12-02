SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57725, 'Confirme SeguridadDB antes de retirar el evento de estado de bóvedas.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Auditoria.Auditoria WHERE CodigoEvento = 'ORG_BOVEDA_EDITADA')
    THROW 57725, 'El evento de estado de bóvedas tiene evidencia y se conserva en el catálogo.', 1;
DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento = 'ORG_BOVEDA_EDITADA';
COMMIT TRANSACTION;
