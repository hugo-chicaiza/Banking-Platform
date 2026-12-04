/* Reversa de E8-07 (CooperativaDB). Un reporte ya ejecutado no se borra: se desactiva. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57920,'Falta confirmar la base destino de E8-07.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57920,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
 DELETE d FROM Reportes.Definicion d WHERE d.Codigo = 'APR-01'
  AND NOT EXISTS (SELECT 1 FROM Reportes.Ejecucion e WHERE e.Codigo=d.Codigo);
 UPDATE Reportes.Definicion SET Estado='I' WHERE Codigo = 'APR-01';
COMMIT TRANSACTION;
