SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57723, 'Confirme SeguridadDB antes de retirar el evento de baja de tarjetas.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Auditoria.Auditoria WHERE CodigoEvento = 'TAR_ANULADA_BAJA_CLIENTE')
    THROW 57723, 'El evento de baja de tarjetas tiene evidencia y se conserva en el catálogo.', 1;
DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento = 'TAR_ANULADA_BAJA_CLIENTE';
COMMIT TRANSACTION;
