/* E4-08 (#386) · Retira la tarea y los eventos que no se hayan usado. Con ejecuciones, la
   tarea se conserva inactiva; con evidencia en la bitácora, el evento se conserva. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57918, 'Confirme SeguridadDB antes de retirar la verificación de saldos.', 1;

BEGIN TRANSACTION;
UPDATE Sistema.Tarea SET Estado = 'I' WHERE Codigo = 'CON_VERIFICAR_SALDOS';
DELETE FROM Sistema.Tarea
WHERE Codigo = 'CON_VERIFICAR_SALDOS'
  AND NOT EXISTS (SELECT 1 FROM Sistema.TareaEjecucion WHERE Codigo = 'CON_VERIFICAR_SALDOS');
DELETE t FROM Auditoria.TipoEvento AS t
WHERE t.CodigoEvento IN ('CON_SALDO_DIFERENCIA', 'CON_SALDO_CORREGIDO')
  AND NOT EXISTS (SELECT 1 FROM Auditoria.vw_Bitacora AS a WHERE a.CodigoEvento = t.CodigoEvento);
COMMIT TRANSACTION;
