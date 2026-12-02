SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57654, 'Confirme SeguridadDB antes de cambiar el catalogo E6-01.', 1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Auditoria.Auditoria WHERE CodigoEvento IN ('CTA_APERTURA','CTA_ANULACION')
)
    THROW 57654, 'Los eventos E6-01 tienen historial de auditoria.', 1;
DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento IN ('CTA_APERTURA','CTA_ANULACION');
COMMIT TRANSACTION;
