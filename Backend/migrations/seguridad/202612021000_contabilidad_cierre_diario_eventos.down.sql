SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57860, 'Confirme SeguridadDB antes de retirar los eventos del cierre diario.', 1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Auditoria.Auditoria
    WHERE CodigoEvento IN ('CON_CIERRE_DIARIO', 'CON_CIERRE_BLOQUEADO')
)
    THROW 57860, 'Los eventos del cierre diario tienen evidencia y se conservan en el catálogo.', 1;
DELETE FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('CON_CIERRE_DIARIO', 'CON_CIERRE_BLOQUEADO');
COMMIT TRANSACTION;
