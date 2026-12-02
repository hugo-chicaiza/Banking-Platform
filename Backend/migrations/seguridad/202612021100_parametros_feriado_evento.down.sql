SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57880, 'Confirme SeguridadDB antes de retirar el evento de feriados.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Auditoria.Auditoria WHERE CodigoEvento = 'PAR_FERIADO_EDITADO')
    THROW 57880, 'El evento de feriados tiene evidencia y se conserva en el catálogo.', 1;
DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento = 'PAR_FERIADO_EDITADO';
COMMIT TRANSACTION;
