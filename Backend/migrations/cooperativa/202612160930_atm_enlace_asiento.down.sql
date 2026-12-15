/* Reversa del enlace de asiento ATM: descarta los enlaces guardados. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57630,'Falta confirmar la base destino del enlace de asiento ATM.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'ATM.FK_CuadreATM_Asiento',N'F') IS NOT NULL
    ALTER TABLE ATM.CuadreATM DROP CONSTRAINT FK_CuadreATM_Asiento;
IF COL_LENGTH(N'ATM.CuadreATM',N'IdAsientoContable') IS NOT NULL
    ALTER TABLE ATM.CuadreATM DROP COLUMN IdAsientoContable;
IF OBJECT_ID(N'ATM.FK_GavetaMovimiento_Asiento',N'F') IS NOT NULL
    ALTER TABLE ATM.GavetaMovimiento DROP CONSTRAINT FK_GavetaMovimiento_Asiento;
IF COL_LENGTH(N'ATM.GavetaMovimiento',N'IdAsientoContable') IS NOT NULL
    ALTER TABLE ATM.GavetaMovimiento DROP COLUMN IdAsientoContable;
COMMIT TRANSACTION;
