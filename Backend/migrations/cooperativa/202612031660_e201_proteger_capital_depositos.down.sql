SET XACT_ABORT ON;
BEGIN TRANSACTION;

DROP TRIGGER IF EXISTS Contabilidad.trg_CuentaProducto_CapitalDepositos;
DROP TRIGGER IF EXISTS Contabilidad.trg_CuentasContables_CapitalDepositos;

COMMIT TRANSACTION;
