/* E8-07 · Reporte APR-01 de historial y antigüedad de aprobaciones (CooperativaDB). Aditiva; requiere E8-03. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57920,'Falta confirmar la base destino de E8-07.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57920,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
 INSERT Reportes.Definicion(Codigo,Nombre,Modulo,Roles,RangoMaximoDias,FilasMaximas,Formatos)
 SELECT s.Codigo,s.Nombre,'aprobaciones',s.Roles,s.Dias,s.Filas,'CSV,PDF'
 FROM (VALUES
  ('APR-01',N'Historial y antigüedad de aprobaciones','ADMIN,SUPERVISOR,AUDITOR',366,50000)
 ) AS s(Codigo,Nombre,Roles,Dias,Filas)
 WHERE NOT EXISTS (SELECT 1 FROM Reportes.Definicion d WITH (UPDLOCK,HOLDLOCK) WHERE d.Codigo=s.Codigo);
COMMIT TRANSACTION;
