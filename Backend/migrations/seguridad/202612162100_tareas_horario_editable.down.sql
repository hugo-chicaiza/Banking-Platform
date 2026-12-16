/* Reversa del horario editable de tareas (SeguridadDB). Un tipo de evento ya usado en Auditoria no se borra: se desactiva. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57950,'Falta confirmar la base destino de la migracion de horario de tareas.',1;
IF DB_NAME()<>N'SeguridadDB' THROW 57950,'La migracion requiere SeguridadDB.',1;
BEGIN TRANSACTION;
 DELETE t FROM Auditoria.TipoEvento t
 WHERE t.CodigoEvento = 'SIS_TAREA_HORARIO'
   AND NOT EXISTS (
       SELECT 1 FROM Auditoria.vw_Bitacora a
       WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = t.CodigoEvento
   );
 UPDATE Auditoria.TipoEvento SET Estado = 'I' WHERE CodigoEvento = 'SIS_TAREA_HORARIO';
COMMIT TRANSACTION;
IF COL_LENGTH('Sistema.Tarea','HorarioIntervaloSeg') IS NOT NULL
 ALTER TABLE Sistema.Tarea DROP CONSTRAINT CK_Tarea_HorarioIntervalo;
IF COL_LENGTH('Sistema.Tarea','HorarioIntervaloSeg') IS NOT NULL
 ALTER TABLE Sistema.Tarea DROP COLUMN HorarioIntervaloSeg;
IF COL_LENGTH('Sistema.Tarea','HorarioHora') IS NOT NULL
 ALTER TABLE Sistema.Tarea DROP CONSTRAINT CK_Tarea_HorarioHora;
IF COL_LENGTH('Sistema.Tarea','HorarioHora') IS NOT NULL
 ALTER TABLE Sistema.Tarea DROP COLUMN HorarioHora;
