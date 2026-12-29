-- multientidad: una-vez
/* #845 · Retira la tarea y los eventos; con historial se conservan inactivos. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;

BEGIN TRANSACTION;
UPDATE Sistema.Tarea SET Estado = 'I' WHERE Codigo = 'TRX_VENCER_INUSUALES';
DELETE FROM Sistema.Tarea
WHERE Codigo = 'TRX_VENCER_INUSUALES'
  AND NOT EXISTS (SELECT 1 FROM Sistema.TareaEjecucion WHERE Codigo = 'TRX_VENCER_INUSUALES')
  AND NOT EXISTS (SELECT 1 FROM Sistema.TareaEntidad WHERE Codigo = 'TRX_VENCER_INUSUALES');
UPDATE Auditoria.TipoEvento SET Estado = 'I'
WHERE CodigoEvento IN ('TRX_INUSUAL_RETENIDA', 'TRX_INUSUAL_CONFIRMADA', 'TRX_INUSUAL_RECHAZADA',
                       'TRX_INUSUAL_EXPIRADA', 'TRX_INUSUAL_FALLIDA');
DELETE t FROM Auditoria.TipoEvento AS t
WHERE t.CodigoEvento IN ('TRX_INUSUAL_RETENIDA', 'TRX_INUSUAL_CONFIRMADA', 'TRX_INUSUAL_RECHAZADA',
                         'TRX_INUSUAL_EXPIRADA', 'TRX_INUSUAL_FALLIDA')
  AND NOT EXISTS (SELECT 1 FROM Auditoria.vw_Bitacora AS a
                  WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = t.CodigoEvento);
COMMIT TRANSACTION;
