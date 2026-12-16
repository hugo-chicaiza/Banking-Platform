/* E8-08b · Evento de auditoria SIS_TAREA_ESTADO para cambio de estado (activar/desactivar) de tareas (SeguridadDB). Aditiva. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57940,'Falta confirmar la base destino de E8-08b.',1;
IF DB_NAME()<>N'SeguridadDB' THROW 57940,'La migracion requiere SeguridadDB.',1;
BEGIN TRANSACTION;
 INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
 SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
 FROM (VALUES ('SIS_TAREA_ESTADO', 'sistema', 'Seguridad', 0))
     AS e(CodigoEvento, Modulo, Severidad, EnTransaccion)
 WHERE NOT EXISTS (
     SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
     WHERE CodigoEvento = e.CodigoEvento
 );
COMMIT TRANSACTION;
