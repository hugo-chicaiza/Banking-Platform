-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57940,'Confirme el destino de reportes SEG.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57940,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
 INSERT Reportes.Definicion(Codigo,Nombre,Modulo,Roles,RangoMaximoDias,FilasMaximas,Formatos)
 SELECT s.Codigo,s.Nombre,s.Modulo,s.Roles,s.Dias,s.Filas,'CSV,PDF'
 FROM (VALUES
  ('SEG-01',N'Perfiles excesivos y solapados','seguridad','ADMIN,AUDITOR',31,50000),
  ('SEG-02',N'Permisos vigentes','seguridad','ADMIN,AUDITOR',31,50000),
  ('SEG-03',N'Accesos fuera de horario','seguridad','ADMIN,AUDITOR',93,50000),
  ('SEG-05',N'Bloqueos de personal','seguridad','ADMIN,AUDITOR',93,50000),
  ('SEG-06',N'Ingresos del personal','seguridad','ADMIN,AUDITOR',93,50000),
  ('SEG-07',N'Actividad administrativa','seguridad','ADMIN,AUDITOR',93,50000),
  ('SEG-04',N'Claves fallidas del proveedor','seguridad','ADMIN,AUDITOR',93,50000)
 ) AS s(Codigo,Nombre,Modulo,Roles,Dias,Filas)
 WHERE NOT EXISTS (SELECT 1 FROM Reportes.Definicion d WITH (UPDLOCK,HOLDLOCK) WHERE d.Codigo=s.Codigo);
COMMIT TRANSACTION;
