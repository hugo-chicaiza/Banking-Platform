CREATE   PROCEDURE Cuentas.usp_AplicarMovimientoCuenta
    @IdTransaccion bigint, @IdCuenta int, @TipoMovimiento char(1), @RolCuenta varchar(7) = NULL,
    @Monto decimal(18,2), @IdFechaContable int, @IdMovimiento bigint = NULL OUTPUT
AS
/* T-05: aplica un débito o crédito a la cuenta con bloqueo de fila (UPDLOCK), para que dos
   operaciones simultáneas no lean el mismo saldo. Registra el movimiento y actualiza el saldo
   en la misma transacción. */
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    DECLARE @TranInicial int = @@TRANCOUNT, @Saldo decimal(18,2), @Retenido decimal(18,2), @Posterior decimal(18,2);
    DECLARE @Ahora datetime2 = CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time' AS datetime2);
    IF @TipoMovimiento NOT IN ('C','D') OR @Monto IS NULL OR @Monto <= 0
        THROW 52201, N'Movimiento inválido: tipo C o D y monto mayor a 0.', 1;
    BEGIN TRY
        IF @TranInicial = 0 BEGIN TRANSACTION;
        SELECT @Saldo = Saldo, @Retenido = SaldoRetenido FROM Cuentas.Cuenta WITH (UPDLOCK, HOLDLOCK) WHERE IdCuenta = @IdCuenta;
        IF @Saldo IS NULL THROW 52202, N'La cuenta no existe.', 1;
        SET @Posterior = CASE WHEN @TipoMovimiento = 'C' THEN @Saldo + @Monto ELSE @Saldo - @Monto END;
        IF @TipoMovimiento = 'D' AND @Posterior < @Retenido THROW 52203, N'Fondos insuficientes: el débito afectaría el saldo retenido.', 1;
        INSERT INTO Cuentas.MovimientoTransaccion
            (IdTransaccion, IdCuenta, TipoMovimiento, RolCuenta, Monto, SaldoAnterior, SaldoPosterior, IdFechaContable, FechaHoraSistema)
        VALUES (@IdTransaccion, @IdCuenta, @TipoMovimiento, @RolCuenta, @Monto, @Saldo, @Posterior, @IdFechaContable, @Ahora);
        SET @IdMovimiento = SCOPE_IDENTITY();
        UPDATE Cuentas.Cuenta SET Saldo = @Posterior, FechaUltimoMovimiento = @Ahora WHERE IdCuenta = @IdCuenta;
        IF @TranInicial = 0 COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        IF XACT_STATE() <> 0 AND @TranInicial = 0 ROLLBACK TRANSACTION;
        THROW;
    END CATCH;
END;
