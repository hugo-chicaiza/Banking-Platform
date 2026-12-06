SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57726, 'Confirme SeguridadDB antes de retirar los eventos de E4-01.', 1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Auditoria.Auditoria
    WHERE CodigoEvento IN ('CON_ASIENTO_AUTOMATICO', 'CON_CONTROL_DESCUADRE')
)
    THROW 57726, 'Los eventos de E4-01 tienen evidencia y se conservan en el catalogo.', 1;
DELETE FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('CON_ASIENTO_AUTOMATICO', 'CON_CONTROL_DESCUADRE');
COMMIT TRANSACTION;
