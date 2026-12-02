SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57660, 'Confirme SeguridadDB para E9-06.', 1;
BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Auditoria.EventoDetalle WHERE CodigoEvento='CRE_EXPEDIENTE_CONSULTADO')
    THROW 57660, 'El evento tiene historial y debe conservarse.', 1;
DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento='CRE_EXPEDIENTE_CONSULTADO';
COMMIT TRANSACTION;
