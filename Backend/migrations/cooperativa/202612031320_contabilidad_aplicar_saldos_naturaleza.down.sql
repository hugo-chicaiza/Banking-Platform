/* #628 · Revierte Contabilidad.usp_E401_AplicarSaldos a la versión de
   20261117_e401_versiones.sql (el signo de la cuenta del movimiento sube igual a todas las
   superiores, sin 56107). No cambia ningún saldo: los asientos contabilizados mientras
   estuvo la versión por naturaleza conservan su efecto. Un solo lote y una transacción.
   Idempotente. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57896, 'Confirme la base destino (saldos por naturaleza #628).', 1;
IF OBJECT_ID(N'Contabilidad.CuentasContables', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.MovimientosContables', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.usp_E401_AplicarSaldos', N'P') IS NULL
    THROW 57896, 'Faltan las cuentas, los movimientos o usp_E401_AplicarSaldos (E4-01).', 1;

BEGIN TRANSACTION;

EXEC sys.sp_executesql N'CREATE OR ALTER PROCEDURE Contabilidad.usp_E401_AplicarSaldos @IdAsiento int AS
BEGIN
    SET NOCOUNT ON;
    IF @@TRANCOUNT=0 THROW 56105, N''Se requiere la transacción de origen.'', 1;
    DECLARE @Deltas TABLE (IdCuenta int PRIMARY KEY, Monto decimal(18,2));
    ;WITH delta AS (
        SELECT c.IdCuentaContable,c.IdCuentaSuperior,
               CONVERT(decimal(18,2),CASE WHEN c.Naturaleza=''DEUDORA'' AND m.TipoMovimiento=''DEBITO''
                    OR c.Naturaleza=''ACREEDORA'' AND m.TipoMovimiento=''CREDITO''
                    THEN m.Monto ELSE -m.Monto END) AS Monto
        FROM Contabilidad.MovimientosContables m
        JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
        WHERE m.IdAsientoContable=@IdAsiento
        UNION ALL
        SELECT c.IdCuentaContable,c.IdCuentaSuperior,d.Monto
        FROM delta d JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=d.IdCuentaSuperior
    )
    INSERT @Deltas SELECT IdCuentaContable,SUM(Monto) FROM delta GROUP BY IdCuentaContable;
    DECLARE @Cuenta int, @Monto decimal(18,2);
    DECLARE cuentas CURSOR LOCAL FAST_FORWARD FOR SELECT IdCuenta,Monto FROM @Deltas ORDER BY IdCuenta;
    OPEN cuentas;
    FETCH NEXT FROM cuentas INTO @Cuenta,@Monto;
    WHILE @@FETCH_STATUS=0
    BEGIN
        UPDATE Contabilidad.CuentasContables SET Saldo=Saldo+@Monto,FechaModificacion=SYSDATETIME()
        WHERE IdCuentaContable=@Cuenta;
        FETCH NEXT FROM cuentas INTO @Cuenta,@Monto;
    END;
    CLOSE cuentas;
    DEALLOCATE cuentas;
END;';

IF OBJECT_DEFINITION(OBJECT_ID(N'Contabilidad.usp_E401_AplicarSaldos')) LIKE N'%THROW 56107%'
    THROW 57896, 'usp_E401_AplicarSaldos no volvió a la versión anterior.', 1;

COMMIT TRANSACTION;
