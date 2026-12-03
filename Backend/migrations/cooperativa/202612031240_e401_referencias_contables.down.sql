SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57727, 'Confirme CooperativaDB antes de retirar las referencias contables.', 1;

BEGIN TRANSACTION;
ALTER TABLE Transacciones.Comisiones DROP CONSTRAINT IF EXISTS FK_E401_Comision_CuentaIngreso;
ALTER TABLE Contabilidad.AsientoContable DROP CONSTRAINT IF EXISTS FK_E401_Asiento_Transaccion;
COMMIT TRANSACTION;
