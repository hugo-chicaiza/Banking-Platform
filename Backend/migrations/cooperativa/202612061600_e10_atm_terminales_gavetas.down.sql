/* Reversa de E10 terminales/gavetas (solo fuera de producción, sin datos nuevos). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57610,'Falta confirmar la base destino de E10.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57610,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'ATM.SolicitudEfectivoATM',N'U') IS NOT NULL
 BEGIN
  IF EXISTS (SELECT 1 FROM ATM.SolicitudEfectivoATM) THROW 57612,'Hay solicitudes de efectivo registradas.',1;
  DROP TABLE ATM.SolicitudEfectivoATM;
 END;
IF EXISTS (SELECT 1 FROM ATM.ATM WHERE Estado = 'R')
    THROW 57612,'Hay terminales retirados: la reversa perderia su estado.',1;
IF OBJECT_ID(N'ATM.CuadreATM',N'U') IS NOT NULL AND COL_LENGTH(N'ATM.CuadreATM',N'IdAsientoContable') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = N'FK_CuadreATM_Asiento')
        ALTER TABLE ATM.CuadreATM DROP CONSTRAINT FK_CuadreATM_Asiento;
    ALTER TABLE ATM.CuadreATM DROP COLUMN IdAsientoContable;
END;
IF OBJECT_ID(N'ATM.GavetaMovimiento',N'U') IS NOT NULL AND COL_LENGTH(N'ATM.GavetaMovimiento',N'IdAsientoContable') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = N'FK_GavetaMovimiento_Asiento')
        ALTER TABLE ATM.GavetaMovimiento DROP CONSTRAINT FK_GavetaMovimiento_Asiento;
    ALTER TABLE ATM.GavetaMovimiento DROP COLUMN IdAsientoContable;
END;
IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_ATM_Estado_E10')
    ALTER TABLE ATM.ATM DROP CONSTRAINT CK_ATM_Estado_E10;
/* Las columnas Ubicacion, NumeroSerieATM, FechaUltimoMantenimiento y MotivoEstado se
   conservan: pueden contener datos y no se sabe si existían antes de esta migración. */
COMMIT TRANSACTION;
