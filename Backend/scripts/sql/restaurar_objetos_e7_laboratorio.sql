:ON ERROR EXIT
IF DB_NAME() <> N'CooperativaDB_E7_Institucional_Lab' OR CONVERT(int, SERVERPROPERTY('EngineEdition')) IN (5,8) THROW 57400,'Solo laboratorio local',1;
SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Caja.MovimientosCaja',N'U') IS NULL BEGIN
CREATE TABLE Caja.MovimientosCaja (
    IdMovimientoCaja bigint IDENTITY(1,1) NOT NULL,
    IdTransaccion bigint NOT NULL,
    IdJornadaCaja int NOT NULL,
    IdAgencia char(3) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
    IdTipoMovimiento int NOT NULL,
    Monto decimal(18,2) NOT NULL,
    FechaHora datetime2(7) NOT NULL
        CONSTRAINT DF_MovimientosCaja_FechaHora
        DEFAULT (
            CONVERT(
                datetime2,
                SYSDATETIMEOFFSET()
                AT TIME ZONE 'SA Pacific Standard Time'
            )
        ),
    Observacion varchar(300) COLLATE SQL_Latin1_General_CP1_CI_AS NULL,
    IdAsientoContable int NULL,
    IdFechaContable int NOT NULL,

    CONSTRAINT PK_MovimientosCaja
        PRIMARY KEY CLUSTERED (IdMovimientoCaja),

    CONSTRAINT UQ_MovimientosCaja_Transaccion
        UNIQUE NONCLUSTERED (IdTransaccion),

    CONSTRAINT CK_MovimientosCaja_Monto
        CHECK (Monto > 0),

    CONSTRAINT FK_MovimientosCaja_AsientoContable
        FOREIGN KEY (IdAsientoContable)
        REFERENCES Contabilidad.AsientoContable (IdAsientoContable),

    CONSTRAINT FK_MovimientosCaja_FechaContable
        FOREIGN KEY (IdFechaContable)
        REFERENCES Contabilidad.FechaContable (IdFechaContable),

    CONSTRAINT FK_MovimientosCaja_JornadaAgencia
        FOREIGN KEY (IdJornadaCaja, IdAgencia)
        REFERENCES Caja.JornadasCaja (IdJornadaCaja, IdAgencia),

    CONSTRAINT FK_MovimientosCaja_Tipo
        FOREIGN KEY (IdTipoMovimiento)
        REFERENCES Caja.TipoMovimientoCaja (IdTipoMovimientoCaja),

    CONSTRAINT FK_MovimientosCaja_Transaccion
        FOREIGN KEY (IdTransaccion, IdJornadaCaja)
        REFERENCES Transacciones.Transaccion (IdTransaccion, IdJornadaCaja)
);

CREATE NONCLUSTERED INDEX IX_MovimientosCaja_Jornada
ON Caja.MovimientosCaja (IdJornadaCaja, FechaHora);

CREATE NONCLUSTERED INDEX IX_MovimientosCaja_Transaccion
ON Caja.MovimientosCaja (IdTransaccion);

CREATE NONCLUSTERED INDEX IX_MovimientosCaja_Asiento
ON Caja.MovimientosCaja (IdAsientoContable)
WHERE IdAsientoContable IS NOT NULL;

END;
GO
SET ANSI_NULLS ON;
GO

SET QUOTED_IDENTIFIER ON;
GO

CREATE OR ALTER PROCEDURE Cuentas.usp_AplicarMovimientoCuenta
    @IdTransaccion bigint,
    @IdCuenta int,
    @TipoMovimiento char(1),
    @RolCuenta varchar(7) = NULL,
    @Monto decimal(18,2),
    @IdFechaContable int,
    @IdMovimiento bigint = NULL OUTPUT
AS
/* T-05: aplica un débito o crédito a la cuenta con bloqueo de fila (UPDLOCK), para que dos
   operaciones simultáneas no lean el mismo saldo. Registra el movimiento y actualiza el saldo
   en la misma transacción. */
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    DECLARE
        @TranInicial int = @@TRANCOUNT,
        @Saldo decimal(18,2),
        @Retenido decimal(18,2),
        @Posterior decimal(18,2);

    DECLARE @Ahora datetime2 = CAST(
        SYSDATETIMEOFFSET()
        AT TIME ZONE 'SA Pacific Standard Time'
        AS datetime2
    );

    IF @TipoMovimiento NOT IN ('C','D')
        OR @Monto IS NULL
        OR @Monto <= 0
        THROW 52201, N'Movimiento inválido: tipo C o D y monto mayor a 0.', 1;

    BEGIN TRY
        IF @TranInicial = 0
            BEGIN TRANSACTION;

        SELECT
            @Saldo = Saldo,
            @Retenido = SaldoRetenido
        FROM Cuentas.Cuenta WITH (UPDLOCK, HOLDLOCK)
        WHERE IdCuenta = @IdCuenta;

        IF @Saldo IS NULL
            THROW 52202, N'La cuenta no existe.', 1;

        SET @Posterior = CASE
            WHEN @TipoMovimiento = 'C'
                THEN @Saldo + @Monto
            ELSE @Saldo - @Monto
        END;

        IF @TipoMovimiento = 'D'
            AND @Posterior < @Retenido
            THROW 52203, N'Fondos insuficientes: el débito afectaría el saldo retenido.', 1;

        INSERT INTO Cuentas.MovimientoTransaccion (
            IdTransaccion,
            IdCuenta,
            TipoMovimiento,
            RolCuenta,
            Monto,
            SaldoAnterior,
            SaldoPosterior,
            IdFechaContable,
            FechaHoraSistema
        )
        VALUES (
            @IdTransaccion,
            @IdCuenta,
            @TipoMovimiento,
            @RolCuenta,
            @Monto,
            @Saldo,
            @Posterior,
            @IdFechaContable,
            @Ahora
        );

        SET @IdMovimiento = SCOPE_IDENTITY();

        UPDATE Cuentas.Cuenta
        SET
            Saldo = @Posterior,
            FechaUltimoMovimiento = @Ahora
        WHERE IdCuenta = @IdCuenta;

        IF @TranInicial = 0
            COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        IF XACT_STATE() <> 0
            AND @TranInicial = 0
            ROLLBACK TRANSACTION;

        THROW;
    END CATCH;
END;
GO

COMMIT;
GO
