/* Reversa de E8-05. Un reporte ya ejecutado no se borra (su historial lo referencia): se desactiva. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57801,'Falta confirmar la base destino de E8-05.',1;
BEGIN TRANSACTION;
 DELETE d FROM Reportes.Definicion d WHERE d.Codigo IN ('CON-01','CON-02')
  AND NOT EXISTS (SELECT 1 FROM Reportes.Ejecucion e WHERE e.Codigo=d.Codigo);
 UPDATE Reportes.Definicion SET Estado='I' WHERE Codigo IN ('CON-01','CON-02');
COMMIT TRANSACTION;
