/* E8-08 · Reporte SIS-01 de ejecucion de tareas programadas (CooperativaDB). Aditiva; requiere E8-03. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57940,'Falta confirmar la base destino de E8-08.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57940,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
 INSERT Reportes.Definicion(Codigo,Nombre,Modulo,Roles,RangoMaximoDias,FilasMaximas,Formatos)
 SELECT s.Codigo,s.Nombre,s.Modulo,s.Roles,s.Dias,s.Filas,'CSV,PDF'
 FROM (VALUES
  ('SIS-01',N'Ejecución de tareas programadas','sistema','ADMIN,AUDITOR',366,50000)
 ) AS s(Codigo,Nombre,Modulo,Roles,Dias,Filas)
 WHERE NOT EXISTS (SELECT 1 FROM Reportes.Definicion d WITH (UPDLOCK,HOLDLOCK) WHERE d.Codigo=s.Codigo);
COMMIT TRANSACTION;
