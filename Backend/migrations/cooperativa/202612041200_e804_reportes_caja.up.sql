/* E8-04 · Reportes CAJ-01 y TRX-01 de caja y transacciones (CooperativaDB). Aditiva; requiere E8-03. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57930,'Falta confirmar la base destino de E8-04.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57930,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
 INSERT Reportes.Definicion(Codigo,Nombre,Modulo,Roles,RangoMaximoDias,FilasMaximas,Formatos)
 SELECT s.Codigo,s.Nombre,s.Modulo,s.Roles,s.Dias,s.Filas,'CSV,PDF'
 FROM (VALUES
  ('CAJ-01',N'Parte diario de caja','caja','SUPERVISOR,CONTADOR,AUDITOR,ADMIN',1,50000),
  ('TRX-01',N'Listado de transacciones','transacciones','SUPERVISOR,AUDITOR,CONTADOR,ADMIN',31,50000)
 ) AS s(Codigo,Nombre,Modulo,Roles,Dias,Filas)
 WHERE NOT EXISTS (SELECT 1 FROM Reportes.Definicion d WITH (UPDLOCK,HOLDLOCK) WHERE d.Codigo=s.Codigo);
COMMIT TRANSACTION;
