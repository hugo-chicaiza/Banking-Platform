/* Reversa del cierre de cuadres ATM: solo si ningún cuadre tiene datos de cierre. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57620,'Falta confirmar la base destino del cierre de cuadres ATM.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57620,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
IF COL_LENGTH(N'ATM.CuadreATM',N'IdCerradoPor') IS NOT NULL
   AND EXISTS (SELECT 1 FROM ATM.CuadreATM WHERE IdCerradoPor IS NOT NULL)
    THROW 57621,'Hay cuadres cerrados con resolución registrada.',1;
IF OBJECT_ID(N'ATM.CK_CuadreATM_Cierre',N'C') IS NOT NULL
    ALTER TABLE ATM.CuadreATM DROP CONSTRAINT CK_CuadreATM_Cierre;
IF COL_LENGTH(N'ATM.CuadreATM',N'FechaHoraCierre') IS NOT NULL ALTER TABLE ATM.CuadreATM DROP COLUMN FechaHoraCierre;
IF COL_LENGTH(N'ATM.CuadreATM',N'IdCerradoPor') IS NOT NULL ALTER TABLE ATM.CuadreATM DROP COLUMN IdCerradoPor;
IF COL_LENGTH(N'ATM.CuadreATM',N'ResolucionCierre') IS NOT NULL ALTER TABLE ATM.CuadreATM DROP COLUMN ResolucionCierre;
COMMIT TRANSACTION;
