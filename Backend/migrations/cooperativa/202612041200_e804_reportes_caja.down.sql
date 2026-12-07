/* Reversa de E8-04 (CooperativaDB). Un reporte ya ejecutado no se borra: se desactiva. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57930,'Falta confirmar la base destino de E8-04.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57930,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
 DELETE d FROM Reportes.Definicion d WHERE d.Codigo IN ('CAJ-01','TRX-01')
  AND NOT EXISTS (SELECT 1 FROM Reportes.Ejecucion e WHERE e.Codigo=d.Codigo);
 UPDATE Reportes.Definicion SET Estado='I' WHERE Codigo IN ('CAJ-01','TRX-01');
COMMIT TRANSACTION;
