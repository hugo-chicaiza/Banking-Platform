SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57727, 'Confirme CooperativaDB antes de instalar las referencias contables.', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (
    SELECT 1 FROM sys.foreign_keys
    WHERE parent_object_id = OBJECT_ID(N'Contabilidad.AsientoContable')
      AND name = N'FK_E401_Asiento_Transaccion'
)
    ALTER TABLE Contabilidad.AsientoContable WITH CHECK
        ADD CONSTRAINT FK_E401_Asiento_Transaccion
        FOREIGN KEY (IdTransaccion) REFERENCES Transacciones.Transaccion (IdTransaccion);

IF NOT EXISTS (
    SELECT 1 FROM sys.foreign_keys
    WHERE parent_object_id = OBJECT_ID(N'Transacciones.Comisiones')
      AND name = N'FK_E401_Comision_CuentaIngreso'
)
    ALTER TABLE Transacciones.Comisiones WITH CHECK
        ADD CONSTRAINT FK_E401_Comision_CuentaIngreso
        FOREIGN KEY (IdCuentaContableIngreso)
        REFERENCES Contabilidad.CuentasContables (IdCuentaContable);

ALTER TABLE Contabilidad.AsientoContable WITH CHECK CHECK CONSTRAINT FK_E401_Asiento_Transaccion;
ALTER TABLE Transacciones.Comisiones WITH CHECK CHECK CONSTRAINT FK_E401_Comision_CuentaIngreso;
COMMIT TRANSACTION;
