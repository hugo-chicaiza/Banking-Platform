/* E10-03 · Enlace de asiento contable en ATM.CuadreATM y ATM.GavetaMovimiento (CooperativaDB).
   Columnas nulas: un cuadre sin diferencia o un movimiento anterior no tienen asiento.
   Repetible. Reversión: .down.sql. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57630,'Falta confirmar la base destino del enlace de asiento ATM.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57630,'La migracion requiere CooperativaDB.',1;
IF OBJECT_ID(N'Contabilidad.AsientoContable',N'U') IS NULL THROW 57631,'Falta Contabilidad.AsientoContable.',1;
BEGIN TRANSACTION;
IF COL_LENGTH(N'ATM.CuadreATM',N'IdAsientoContable') IS NULL
    ALTER TABLE ATM.CuadreATM ADD IdAsientoContable int NULL
        CONSTRAINT FK_CuadreATM_Asiento REFERENCES Contabilidad.AsientoContable (IdAsientoContable);
IF COL_LENGTH(N'ATM.GavetaMovimiento',N'IdAsientoContable') IS NULL
    ALTER TABLE ATM.GavetaMovimiento ADD IdAsientoContable int NULL
        CONSTRAINT FK_GavetaMovimiento_Asiento REFERENCES Contabilidad.AsientoContable (IdAsientoContable);
COMMIT TRANSACTION;
