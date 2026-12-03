/* E8-05 #416 · Filas de los reportes contables CON-01 y CON-02 (CooperativaDB). Aditiva; requiere E8-03.
   Los consultan los mismos roles que los libros contables: no se crea ningún permiso en WorkOS. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57801,'Falta confirmar la base destino de E8-05.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57801,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
 INSERT Reportes.Definicion(Codigo,Nombre,Modulo,Roles,RangoMaximoDias,FilasMaximas,Formatos)
 SELECT s.Codigo,s.Nombre,'contabilidad','CONTADOR,AUDITOR,ADMIN,SUPERVISOR',s.Dias,s.Filas,'CSV,PDF'
 FROM (VALUES ('CON-01',N'Balance de comprobación',366,50000),
              ('CON-02',N'Conciliación de efectivo y asientos',366,50000)) AS s(Codigo,Nombre,Dias,Filas)
 WHERE NOT EXISTS (SELECT 1 FROM Reportes.Definicion d WITH (UPDLOCK,HOLDLOCK) WHERE d.Codigo=s.Codigo);
COMMIT TRANSACTION;
