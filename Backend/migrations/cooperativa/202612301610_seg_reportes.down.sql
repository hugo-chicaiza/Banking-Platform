-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57940,'Confirme el destino de reportes SEG.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57940,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
 DELETE FROM Reportes.Definicion WHERE Codigo IN ('SEG-01','SEG-02','SEG-03','SEG-04','SEG-05','SEG-06','SEG-07');
COMMIT TRANSACTION;
