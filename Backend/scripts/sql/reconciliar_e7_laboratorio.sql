/* Exclusivo de la importación institucional local de E7. */
SET XACT_ABORT ON;
SET NOCOUNT ON;
IF DB_NAME() <> N'CooperativaDB_E7_Institucional_Lab'
    OR CONVERT(int, SERVERPROPERTY('EngineEdition')) IN (5, 8)
    THROW 57400, 'Destino inválido para la reconciliación E7.', 1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID(N'Cuentas.Cuenta')
      AND name IN (N'Saldo', N'SaldoRetenido') AND precision <> 18
)
BEGIN
    ALTER TABLE Cuentas.Cuenta ALTER COLUMN Saldo decimal(18,2) NOT NULL;
    ALTER TABLE Cuentas.Cuenta ALTER COLUMN SaldoRetenido decimal(18,2) NOT NULL;
END;
IF OBJECT_ID(N'LocalE7.EsquemaConciliado', N'U') IS NOT NULL
BEGIN
    COMMIT;
    RETURN;
END;

IF EXISTS (SELECT 1 FROM Cuentas.MovimientoTransaccion WITH (TABLOCKX, HOLDLOCK))
    OR EXISTS (SELECT 1 FROM Transacciones.Transaccion WITH (TABLOCKX, HOLDLOCK))
    THROW 57401, 'La importación ya tiene historia. Revisar el mapeo y preservar columnas heredadas antes de continuar.', 1;

-- Cada IdTerminal original debe conservar su identidad como FK a ATM.ATM.IdATM.
IF (SELECT COUNT(*) FROM sys.foreign_key_columns AS f
    WHERE f.parent_object_id IN (OBJECT_ID('Transacciones.Transaccion'), OBJECT_ID('ATM.Gaveta'))
      AND COL_NAME(f.parent_object_id, f.parent_column_id) = N'IdTerminal'
      AND f.referenced_object_id = OBJECT_ID(N'ATM.ATM')
      AND COL_NAME(f.referenced_object_id, f.referenced_column_id) = N'IdATM') <> 2
    THROW 57402, 'No se pudo acreditar la correspondencia IdTerminal a IdATM.', 1;
EXEC sys.sp_rename N'Transacciones.Transaccion.IdTerminal', N'IdATM', N'COLUMN';
EXEC sys.sp_rename N'ATM.Gaveta.IdTerminal', N'IdATM', N'COLUMN';
EXEC sys.sp_rename N'ATM.FK_Gaveta_Terminal', N'FK_Gaveta_ATM', N'OBJECT';
ALTER TABLE ATM.Gaveta WITH CHECK CHECK CONSTRAINT FK_Gaveta_ATM, FK_Gaveta_Denominacion;

ALTER TABLE Caja.JornadasCaja ADD
    CONSTRAINT UQ_JornadasCaja_Jornada_Agencia UNIQUE NONCLUSTERED (IdJornadaCaja, IdAgencia),
    CONSTRAINT UQ_JornadasCaja_Jornada_Usuario_Dinero UNIQUE NONCLUSTERED (IdJornadaCaja, IdUsuario, DineroInicial);
ALTER TABLE Transacciones.Transaccion ADD
    CONSTRAINT UQ_Transaccion_Transaccion_Jornada UNIQUE NONCLUSTERED (IdTransaccion, IdJornadaCaja);
CREATE UNIQUE NONCLUSTERED INDEX UX_Transaccion_UnReverso
    ON Transacciones.Transaccion (IdTransaccionRelacionada) WHERE TipoOperacion = 'Reverso';

DECLARE @sql nvarchar(max) = N'';
SELECT @sql += N'ALTER TABLE ' + QUOTENAME(OBJECT_SCHEMA_NAME(d.parent_object_id))
    + N'.' + QUOTENAME(OBJECT_NAME(d.parent_object_id)) + N' DROP CONSTRAINT ' + QUOTENAME(d.name) + N';'
FROM sys.default_constraints AS d
WHERE (d.parent_object_id = OBJECT_ID('Cuentas.MovimientoTransaccion')
       AND COL_NAME(d.parent_object_id, d.parent_column_id) IN ('CodigoMoneda','FechaHoraSistema'))
   OR (d.parent_object_id = OBJECT_ID('Transacciones.Transaccion')
       AND COL_NAME(d.parent_object_id, d.parent_column_id)
           IN ('CodigoMoneda','MacValidado','FechaHoraSistema','FechaRegistro','FechaSistema','HoraSistema'))
   OR (d.parent_object_id = OBJECT_ID('ATM.Gaveta')
       AND COL_NAME(d.parent_object_id, d.parent_column_id) = 'FechaRegistro');
EXEC sys.sp_executesql @sql;

ALTER TABLE Transacciones.Transaccion DROP COLUMN CodigoMoneda, MacValidado;
ALTER TABLE Transacciones.Transaccion ALTER COLUMN Monto decimal(18,2) NOT NULL;
ALTER TABLE Transacciones.Transaccion ALTER COLUMN CreadoPor int NOT NULL;
DROP INDEX IX_Transaccion_Cuenta_Fecha ON Transacciones.Transaccion;
DROP INDEX IX_Transaccion_FechaContable ON Transacciones.Transaccion;
DROP INDEX IX_Transaccion_Tarjeta_Fecha ON Transacciones.Transaccion;
ALTER TABLE Transacciones.Transaccion ALTER COLUMN IdFechaContable int NOT NULL;
CREATE NONCLUSTERED INDEX IX_Transaccion_Cuenta_Fecha ON Transacciones.Transaccion
    (IdCuenta, IdFechaContable) WITH (FILLFACTOR=100);
CREATE NONCLUSTERED INDEX IX_Transaccion_FechaContable ON Transacciones.Transaccion
    (IdFechaContable, Estado) WITH (FILLFACTOR=100);
CREATE NONCLUSTERED INDEX IX_Transaccion_Tarjeta_Fecha ON Transacciones.Transaccion
    (IdTarjeta, IdFechaContable) WITH (FILLFACTOR=100);
ALTER TABLE Transacciones.Transaccion ADD
    DEFAULT (CONVERT(datetime2, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time')) FOR FechaHoraSistema,
    DEFAULT (CONVERT(datetime2, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time')) FOR FechaRegistro,
    DEFAULT (CONVERT(date, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time')) FOR FechaSistema,
    DEFAULT (CONVERT(time, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time')) FOR HoraSistema;
ALTER TABLE ATM.Gaveta ADD
    DEFAULT (CONVERT(datetime2, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time')) FOR FechaRegistro;

DROP INDEX IX_MovimientoTransaccion_Cuenta_Fecha ON Cuentas.MovimientoTransaccion;
ALTER TABLE Cuentas.MovimientoTransaccion DROP COLUMN FechaContable, CodigoMoneda;
ALTER TABLE Cuentas.MovimientoTransaccion ADD IdFechaContable int NOT NULL;
ALTER TABLE Cuentas.MovimientoTransaccion ALTER COLUMN Monto decimal(18,2) NOT NULL;
ALTER TABLE Cuentas.MovimientoTransaccion ALTER COLUMN SaldoAnterior decimal(18,2) NOT NULL;
ALTER TABLE Cuentas.MovimientoTransaccion ALTER COLUMN SaldoPosterior decimal(18,2) NOT NULL;
ALTER TABLE Cuentas.MovimientoTransaccion ADD CONSTRAINT DF_MovimientoTransaccion_FechaHoraSistema
    DEFAULT (CONVERT(datetime2, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time')) FOR FechaHoraSistema;
ALTER TABLE Cuentas.MovimientoTransaccion WITH CHECK ADD CONSTRAINT FK_MovimientoTransaccion_FechaContable
    FOREIGN KEY (IdFechaContable) REFERENCES Contabilidad.FechaContable (IdFechaContable);
ALTER TABLE Cuentas.MovimientoTransaccion WITH CHECK CHECK CONSTRAINT ALL;
-- Se conserva la forma comprobada del índice de la copia, con la nueva clave.
EXEC(N'CREATE NONCLUSTERED INDEX IX_MovimientoTransaccion_Cuenta_Fecha
       ON Cuentas.MovimientoTransaccion (IdCuenta, IdFechaContable) WITH (FILLFACTOR=100);');

EXEC(N'CREATE SCHEMA LocalE7;');
EXEC(N'CREATE TABLE LocalE7.EsquemaConciliado (AplicadoEn datetime2 NOT NULL DEFAULT SYSUTCDATETIME());
       INSERT LocalE7.EsquemaConciliado DEFAULT VALUES;');
COMMIT;
