-- multientidad: una-vez
/* E4-05 (#2357) · Evento de auditoria de la generacion anual del calendario. Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58461, N'Confirme SeguridadDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES ('CON_CALENDARIO_GENERADO', 'contabilidad', 'Sensible', 1))
    AS e(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
                  WHERE CodigoEvento = e.CodigoEvento);

/* Tras una reversion con uso quedo desactivado */
UPDATE Auditoria.TipoEvento SET Estado = 'A'
WHERE CodigoEvento = 'CON_CALENDARIO_GENERADO' AND Estado <> 'A';

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
