SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57653, 'Confirme SeguridadDB antes de revertir la consulta de cuentas.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Auditoria.Auditoria WHERE CodigoEvento = 'CTA_CONSULTA')
    THROW 57653, 'CTA_CONSULTA tiene evidencia; se conserva en el catalogo.', 1;
DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento = 'CTA_CONSULTA';
COMMIT TRANSACTION;
