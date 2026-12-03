/* Reversa de E8-03. Se niega si ya hay ejecuciones o definiciones registradas. Los parámetros quedan (su historial es inmutable). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57801,'Falta confirmar la base destino de E8-03.',1;
IF OBJECT_ID('Reportes.Ejecucion','U') IS NOT NULL AND EXISTS(SELECT 1 FROM Reportes.Ejecucion)
 THROW 57803,'Hay ejecuciones registradas: no se revierte.',1;
IF OBJECT_ID('Reportes.Definicion','U') IS NOT NULL AND EXISTS(SELECT 1 FROM Reportes.Definicion)
 THROW 57803,'Hay definiciones registradas: no se revierte.',1;
BEGIN TRANSACTION;
 DROP TABLE IF EXISTS Reportes.Ejecucion;
 DROP TABLE IF EXISTS Reportes.Definicion;
 IF SCHEMA_ID('Reportes') IS NOT NULL EXEC(N'DROP SCHEMA Reportes');
COMMIT TRANSACTION;
