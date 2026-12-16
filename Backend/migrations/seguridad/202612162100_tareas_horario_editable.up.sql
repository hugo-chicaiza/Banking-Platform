/* Horario de tareas editable por un ADMIN (SeguridadDB). Aditiva y repetible: NULL = el horario del codigo. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57950,'Falta confirmar la base destino de la migracion de horario de tareas.',1;
IF DB_NAME()<>N'SeguridadDB' THROW 57950,'La migracion requiere SeguridadDB.',1;
IF OBJECT_ID('Sistema.Tarea','U') IS NULL THROW 57950,'Falta Sistema.Tarea.',1;
IF COL_LENGTH('Sistema.Tarea','HorarioHora') IS NULL
 ALTER TABLE Sistema.Tarea ADD HorarioHora varchar(5) NULL
  CONSTRAINT CK_Tarea_HorarioHora CHECK (HorarioHora IS NULL OR HorarioHora LIKE '[01][0-9]:[0-5][0-9]' OR HorarioHora LIKE '2[0-3]:[0-5][0-9]');
IF COL_LENGTH('Sistema.Tarea','HorarioIntervaloSeg') IS NULL
 ALTER TABLE Sistema.Tarea ADD HorarioIntervaloSeg int NULL
  CONSTRAINT CK_Tarea_HorarioIntervalo CHECK (HorarioIntervaloSeg IS NULL OR HorarioIntervaloSeg BETWEEN 60 AND 86400);
GO
SET XACT_ABORT ON;
BEGIN TRANSACTION;
 INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
 SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
 FROM (VALUES ('SIS_TAREA_HORARIO', 'sistema', 'Seguridad', 0))
     AS e(CodigoEvento, Modulo, Severidad, EnTransaccion)
 WHERE NOT EXISTS (
     SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
     WHERE CodigoEvento = e.CodigoEvento
 );
COMMIT TRANSACTION;
