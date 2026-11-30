SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57190, 'Falta confirmar la base destino.', 1;
BEGIN TRANSACTION;
DELETE FROM Sistema.Tarea WHERE Codigo = 'CON_AVISO_CALENDARIO'
    AND NOT EXISTS (SELECT 1 FROM Sistema.TareaEjecucion WHERE Codigo = 'CON_AVISO_CALENDARIO');
-- El tipo de evento queda disponible para interpretar el historial de auditor?a.
COMMIT TRANSACTION;
