-- multientidad: una-vez
/* NOT-I01.2 (#837) · Retira la tarea y el evento; con historial se conservan inactivos. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;

BEGIN TRANSACTION;
UPDATE Sistema.Tarea SET Estado = 'I' WHERE Codigo = 'NOT_DESPACHAR';
DELETE FROM Sistema.Tarea
WHERE Codigo = 'NOT_DESPACHAR'
  AND NOT EXISTS (SELECT 1 FROM Sistema.TareaEjecucion WHERE Codigo = 'NOT_DESPACHAR')
  AND NOT EXISTS (SELECT 1 FROM Sistema.TareaEntidad WHERE Codigo = 'NOT_DESPACHAR');
UPDATE Auditoria.TipoEvento SET Estado = 'I' WHERE CodigoEvento = 'NOT_ENVIO_CONSULTADO';
DELETE t FROM Auditoria.TipoEvento AS t
WHERE t.CodigoEvento = 'NOT_ENVIO_CONSULTADO'
  AND NOT EXISTS (SELECT 1 FROM Auditoria.vw_Bitacora AS a
                  WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = t.CodigoEvento);
COMMIT TRANSACTION;
