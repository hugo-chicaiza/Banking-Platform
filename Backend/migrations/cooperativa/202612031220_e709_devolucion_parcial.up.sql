SET XACT_ABORT ON;
BEGIN TRANSACTION;
ALTER TABLE Caja.CuadreCaja ADD BorradorConteo nvarchar(max) NULL;
CREATE TABLE Caja.SolicitudDevolucion (
    IdJornadaCaja int NOT NULL REFERENCES Caja.JornadasCaja(IdJornadaCaja),
    Clave varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    SolicitadoPor int NOT NULL,
    AutorizadoPor int NOT NULL,
    Datos nvarchar(max) NOT NULL CHECK (ISJSON(Datos) = 1),
    Resultado nvarchar(max) NULL,
    Monto decimal(18,2) NOT NULL CHECK (Monto > 0),
    Cancelada bit NOT NULL DEFAULT (0),
    CONSTRAINT PK_SolicitudDevolucion PRIMARY KEY (IdJornadaCaja, Clave),
    CONSTRAINT CK_SolicitudDevolucion_Custodia CHECK (SolicitadoPor <> AutorizadoPor)
);
GO
ALTER TABLE Caja.DevolucionesCaja ALTER COLUMN IdCuadreCaja int NULL;
ALTER TABLE Caja.DevolucionesCaja ADD
    IdAsientoContable int NULL CONSTRAINT FK_DevolucionesCaja_Asiento
        REFERENCES Contabilidad.AsientoContable(IdAsientoContable),
    ClaveIdempotencia varchar(64) COLLATE Latin1_General_100_BIN2 NULL,
    HuellaPeticion binary(32) NULL,
    SuperaLimiteAlRegistrar bit NULL;
GO
CREATE UNIQUE INDEX UX_DevolucionesCaja_Clave
    ON Caja.DevolucionesCaja (IdJornadaCaja, ClaveIdempotencia)
    WHERE ClaveIdempotencia IS NOT NULL;
GO
UPDATE d SET IdAsientoContable = m.IdAsientoContable
FROM Caja.DevolucionesCaja d
JOIN Boveda.MovimientoBoveda m ON m.IdMovimiento = d.IdMovimientoBoveda
WHERE m.IdAsientoContable IS NOT NULL;
GO
CREATE OR ALTER PROCEDURE [Caja].[usp_RegistrarDevolucionCaja]
    @IdJornadaCaja      int,
    @IdCuadreCaja       int,
    @IdBovedaDestino    int,
    @AutorizadoPor      int,
    @DesgloseJson       nvarchar(max),          -- [{"IdDenominacion":1,"Cantidad":24}, ...]
    @Observacion        varchar(500) = NULL,
    @IdDevolucionCaja   int          = NULL OUTPUT,
    @IdMovimientoBoveda bigint       = NULL OUTPUT,
    @SuperaLimiteMaximo bit          = NULL OUTPUT,
    @Clave              varchar(64)  = NULL,
    @Huella             binary(32)   = NULL,
    @Repetida           bit          = NULL OUTPUT
AS
/* Comparte la escritura de caja y boveda entre devoluciones parciales y finales. */
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET @Repetida = 0;
    SET @IdDevolucionCaja = NULL;
    SET @IdMovimientoBoveda = NULL;
    DECLARE @TranInicial int = @@TRANCOUNT;
    DECLARE @Ahora datetime2 = CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time' AS datetime2);
    DECLARE @Cajero int, @AgenciaJornada char(3), @EstadoJornada varchar(20);
    DECLARE @AgenciaBoveda char(3), @EstadoBoveda char(1), @SaldoAnterior decimal(18,2), @LimiteMaximo decimal(18,2);
    DECLARE @Monto decimal(18,2), @FilasJson int, @Contado decimal(18,2), @IdFechaContable int;
    DECLARE @Apertura datetime2, @Disponible decimal(38,2), @HuellaAnterior binary(32);
    DECLARE @Desglose TABLE (IdDenominacion int NOT NULL PRIMARY KEY, Cantidad int NOT NULL, Valor decimal(10,2) NOT NULL);

    IF @DesgloseJson IS NULL OR ISJSON(@DesgloseJson) <> 1
        THROW 51101, N'El desglose debe ser un JSON válido, por ejemplo [{"IdDenominacion":1,"Cantidad":24}].', 1;
    IF EXISTS (SELECT j.IdDenominacion FROM OPENJSON(@DesgloseJson) WITH (IdDenominacion int '$.IdDenominacion') j
               GROUP BY j.IdDenominacion HAVING COUNT(*) > 1)
        THROW 51102, N'El desglose repite una denominación.', 1;
    SELECT @FilasJson = COUNT(*) FROM OPENJSON(@DesgloseJson);
    INSERT INTO @Desglose (IdDenominacion, Cantidad, Valor)
    SELECT j.IdDenominacion, j.Cantidad, d.Valor
    FROM OPENJSON(@DesgloseJson) WITH (IdDenominacion int '$.IdDenominacion', Cantidad int '$.Cantidad') j
    JOIN Catalogo.Denominacion d ON d.IdDenominacion = j.IdDenominacion AND d.Estado = 'A'
    WHERE j.Cantidad > 0;
    IF @FilasJson = 0 OR @FilasJson <> (SELECT COUNT(*) FROM @Desglose)
        THROW 51103, N'El desglose está vacío, tiene denominaciones inexistentes o inactivas, o cantidades menores o iguales a 0.', 1;
    SELECT @Monto = SUM(Cantidad * Valor) FROM @Desglose;

    BEGIN TRY
        IF @TranInicial = 0 BEGIN TRANSACTION;

        SELECT @Cajero = IdUsuario, @AgenciaJornada = IdAgencia, @EstadoJornada = Estado, @Apertura = FechaHoraApertura
        FROM Caja.JornadasCaja WITH (UPDLOCK, HOLDLOCK) WHERE IdJornadaCaja = @IdJornadaCaja;
        IF @Cajero IS NULL                              THROW 51104, N'La jornada de caja no existe.', 1;
        IF @EstadoJornada NOT IN ('ABIERTA', 'CERRADA') THROW 51105, N'La jornada de caja está CANCELADA.', 1;
        IF @AutorizadoPor = @Cajero                     THROW 51106, N'Doble custodia: quien recibe en bóveda no puede ser el cajero de la jornada.', 1;

        IF @IdCuadreCaja IS NULL
        BEGIN
            IF @TranInicial = 0 OR @Clave IS NULL OR @Huella IS NULL
                THROW 51114, N'La devolución parcial requiere transacción e idempotencia.', 1;
            SELECT @IdDevolucionCaja = IdDevolucionCaja,
                   @IdMovimientoBoveda = IdMovimientoBoveda,
                   @SuperaLimiteMaximo = SuperaLimiteAlRegistrar,
                   @HuellaAnterior = HuellaPeticion
            FROM Caja.DevolucionesCaja
            WHERE IdJornadaCaja = @IdJornadaCaja AND ClaveIdempotencia = @Clave;
            IF @IdDevolucionCaja IS NOT NULL
            BEGIN
                IF @HuellaAnterior <> @Huella
                    THROW 51115, N'La clave ya corresponde a otra devolución.', 1;
                SET @Repetida = 1;
                RETURN;
            END;
            IF @EstadoJornada <> 'ABIERTA'
                THROW 51105, N'La jornada de caja no está abierta.', 1;
            IF EXISTS (SELECT 1 FROM Caja.CuadreCaja WHERE IdJornadaCaja = @IdJornadaCaja)
                THROW 51116, N'La devolución parcial debe preceder al cuadre.', 1;

            SET @IdFechaContable = Contabilidad.fn_IdFechaContable(@Ahora);
            IF @IdFechaContable IS NULL
               OR ISNULL(Contabilidad.fn_IdFechaContable(@Apertura), -1) <> @IdFechaContable
                THROW 51118, N'La jornada superó su corte. Debe cerrarla.', 1;

            SELECT @Disponible = SUM(efectivo.Monto)
            FROM (
                SELECT DineroInicial AS Monto
                FROM Caja.JornadasCaja WHERE IdJornadaCaja = @IdJornadaCaja
                UNION ALL
                SELECT Monto FROM Caja.DotacionesCaja
                WHERE IdJornadaCaja = @IdJornadaCaja AND TipoDotacion = 'ADICIONAL'
                  AND Estado <> 'ANULADA'
                UNION ALL
                SELECT CASE WHEN t.Naturaleza = 'I' THEN m.Monto ELSE -m.Monto END
                FROM Caja.MovimientosCaja m
                JOIN Caja.TipoMovimientoCaja t ON t.IdTipoMovimientoCaja = m.IdTipoMovimiento
                WHERE m.IdJornadaCaja = @IdJornadaCaja
                UNION ALL
                SELECT -Monto FROM Caja.DevolucionesCaja
                WHERE IdJornadaCaja = @IdJornadaCaja AND Estado = 'REGISTRADA'
            ) efectivo;
            IF @Monto > @Disponible
                THROW 51117, N'El efectivo disponible no cubre la devolución parcial.', 1;
        END
        ELSE
        BEGIN
            SELECT @Contado = SaldoFinalFisico, @IdFechaContable = IdFechaContable
            FROM Caja.CuadreCaja WHERE IdCuadreCaja = @IdCuadreCaja AND IdJornadaCaja = @IdJornadaCaja;
            IF @IdFechaContable IS NULL THROW 51107, N'El cuadre indicado no existe o no pertenece a la jornada.', 1;
            IF @Contado IS NULL         THROW 51111, N'El cuadre todavía no tiene el conteo físico (SaldoFinalFisico).', 1;
            IF @Monto <> @Contado       THROW 51112, N'CJ-06: lo devuelto a bóveda debe ser igual a lo contado en el cuadre.', 1;
            IF EXISTS (SELECT 1 FROM Caja.DevolucionesCaja WHERE IdCuadreCaja = @IdCuadreCaja AND Estado <> 'ANULADA')
                THROW 51113, N'El cuadre ya tiene su devolución registrada.', 1;
        END;

        SELECT @AgenciaBoveda = IdAgencia, @EstadoBoveda = Estado, @SaldoAnterior = SaldoActual, @LimiteMaximo = LimiteMaximo
        FROM Boveda.Boveda WITH (UPDLOCK, HOLDLOCK) WHERE IdBoveda = @IdBovedaDestino;
        IF @AgenciaBoveda IS NULL             THROW 51108, N'La bóveda no existe.', 1;
        IF @EstadoBoveda <> 'A'               THROW 51109, N'La bóveda está inactiva.', 1;
        IF @AgenciaBoveda <> @AgenciaJornada  THROW 51110, N'La bóveda y la jornada de caja pertenecen a agencias distintas.', 1;

        INSERT INTO Boveda.MovimientoBoveda
            (IdBoveda, IdBovedaContraparte, TipoMovimiento, Naturaleza, Monto, SaldoAnterior, SaldoPosterior,
             AutorizadoPor, IdUsuarioMovimiento, Observaciones, FechaMovimiento, IdFechaContable)
        VALUES
            (@IdBovedaDestino, NULL, 'DevolucionCaja', 'I', @Monto, @SaldoAnterior, @SaldoAnterior + @Monto, @AutorizadoPor, @Cajero,
             LEFT(CONCAT(N'Devolución de la jornada ', @IdJornadaCaja, ISNULL(N' - ' + @Observacion, N'')), 300),
             @Ahora, @IdFechaContable);
        SET @IdMovimientoBoveda = SCOPE_IDENTITY();

        INSERT INTO Boveda.MovimientoBovedaDenominacion (IdMovimiento, IdDenominacion, Cantidad)
        SELECT @IdMovimientoBoveda, IdDenominacion, Cantidad FROM @Desglose;
        UPDATE bd SET CantidadActual = bd.CantidadActual + d.Cantidad, FechaActualizacion = @Ahora
        FROM Boveda.BovedaDenominacion bd WITH (UPDLOCK) JOIN @Desglose d ON d.IdDenominacion = bd.IdDenominacion
        WHERE bd.IdBoveda = @IdBovedaDestino;
        INSERT INTO Boveda.BovedaDenominacion (IdBoveda, IdDenominacion, CantidadActual, FechaActualizacion)
        SELECT @IdBovedaDestino, d.IdDenominacion, d.Cantidad, @Ahora FROM @Desglose d
        WHERE NOT EXISTS (SELECT 1 FROM Boveda.BovedaDenominacion bd WHERE bd.IdBoveda = @IdBovedaDestino AND bd.IdDenominacion = d.IdDenominacion);
        UPDATE Boveda.Boveda SET SaldoActual = SaldoActual + @Monto WHERE IdBoveda = @IdBovedaDestino;

        SET @SuperaLimiteMaximo = CASE WHEN @SaldoAnterior + @Monto > @LimiteMaximo THEN 1 ELSE 0 END;
        INSERT INTO Caja.DevolucionesCaja
            (IdCuadreCaja, IdJornadaCaja, IdBovedaDestino, AutorizadoPor, Monto, FechaHora, Observacion, IdMovimientoBoveda, IdFechaContable,
             ClaveIdempotencia, HuellaPeticion, SuperaLimiteAlRegistrar)
        VALUES
            (@IdCuadreCaja, @IdJornadaCaja, @IdBovedaDestino, @AutorizadoPor, @Monto, @Ahora, @Observacion, @IdMovimientoBoveda, @IdFechaContable,
             @Clave, @Huella, @SuperaLimiteMaximo);
        SET @IdDevolucionCaja = SCOPE_IDENTITY();
        INSERT INTO Caja.DevolucionCajaDenominacion (IdDevolucionCaja, IdDenominacion, Cantidad)
        SELECT @IdDevolucionCaja, IdDenominacion, Cantidad FROM @Desglose;

        IF @TranInicial = 0 COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        IF XACT_STATE() <> 0 AND @TranInicial = 0 ROLLBACK TRANSACTION;
        THROW;
    END CATCH;
END;
GO
CREATE OR ALTER TRIGGER Caja.trg_CuadreCaja_Totales ON Caja.CuadreCaja
AFTER INSERT, UPDATE AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (
        SELECT 1 FROM inserted c
        OUTER APPLY (
            SELECT
                SUM(CASE WHEN t.TipoTransaccion = 'Deposito'
                    THEN CASE WHEN tm.Naturaleza = 'I' THEN m.Monto ELSE -m.Monto END ELSE 0 END) Dep,
                SUM(CASE WHEN t.TipoTransaccion = 'Retiro'
                    THEN CASE WHEN tm.Naturaleza = 'E' THEN m.Monto ELSE -m.Monto END ELSE 0 END) Ret,
                SUM(CASE WHEN t.TipoTransaccion = 'Pago_Credito'
                    THEN CASE WHEN tm.Naturaleza = 'I' THEN m.Monto ELSE -m.Monto END ELSE 0 END) Pag
            FROM Caja.MovimientosCaja m
            JOIN Caja.TipoMovimientoCaja tm ON tm.IdTipoMovimientoCaja = m.IdTipoMovimiento
            JOIN Transacciones.Transaccion t ON t.IdTransaccion = m.IdTransaccion
            WHERE m.IdJornadaCaja = c.IdJornadaCaja
        ) mv
        OUTER APPLY (
            SELECT SUM(Monto) Dot FROM Caja.DotacionesCaja
            WHERE IdJornadaCaja = c.IdJornadaCaja AND Estado <> 'ANULADA'
              AND TipoDotacion = 'ADICIONAL'
        ) dt
        OUTER APPLY (
            SELECT SUM(Monto) Dev FROM Caja.DevolucionesCaja
            WHERE IdJornadaCaja = c.IdJornadaCaja AND Estado = 'REGISTRADA'
              AND IdCuadreCaja IS NULL
        ) dv
        WHERE c.SaldoFinalFisico IS NOT NULL
          AND (c.TotalDepositos <> ISNULL(mv.Dep,0) OR c.TotalRetiros <> ISNULL(mv.Ret,0)
            OR c.TotalPagos <> ISNULL(mv.Pag,0) OR c.TotalDotaciones <> ISNULL(dt.Dot,0)
            OR c.TotalDevolucionesBoveda <> ISNULL(dv.Dev,0))
    )
        THROW 54001, N'Los totales del cuadre no coinciden con los movimientos de la jornada.', 1;
END;
GO
COMMIT TRANSACTION;
GO
