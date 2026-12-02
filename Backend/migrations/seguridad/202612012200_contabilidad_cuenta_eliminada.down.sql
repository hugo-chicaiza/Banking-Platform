SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57724, 'Confirme SeguridadDB antes de retirar el evento de baja de cuentas.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Auditoria.Auditoria WHERE CodigoEvento = 'CON_CUENTA_ELIMINADA')
    THROW 57724, 'El evento de baja de cuentas tiene evidencia y se conserva en el catálogo.', 1;
DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento = 'CON_CUENTA_ELIMINADA';
COMMIT TRANSACTION;
