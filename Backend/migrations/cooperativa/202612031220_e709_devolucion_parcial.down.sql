SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Caja.DevolucionesCaja WITH (TABLOCKX, HOLDLOCK) WHERE IdCuadreCaja IS NULL)
    THROW 51119, N'Existen devoluciones parciales. No se puede revertir esta migración.', 1;
GO
IF EXISTS (SELECT 1 FROM Caja.SolicitudDevolucion)
    OR EXISTS (SELECT 1 FROM Caja.CuadreCaja WHERE BorradorConteo IS NOT NULL)
    THROW 51119, N'Existen solicitudes de devolucion o borradores de conteo.', 1;
DROP TABLE Caja.SolicitudDevolucion;
ALTER TABLE Caja.CuadreCaja DROP COLUMN BorradorConteo;
DROP INDEX UX_DevolucionesCaja_Clave ON Caja.DevolucionesCaja;
ALTER TABLE Caja.DevolucionesCaja DROP CONSTRAINT FK_DevolucionesCaja_Asiento;
ALTER TABLE Caja.DevolucionesCaja DROP COLUMN
    IdAsientoContable, ClaveIdempotencia, HuellaPeticion, SuperaLimiteAlRegistrar;
DECLARE @TeniaIndice bit = 0;
IF EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID(N'Caja.DevolucionesCaja') AND name = N'IX_DevolucionesCaja_Cuadre'
)
BEGIN
    SET @TeniaIndice = 1;
    DROP INDEX IX_DevolucionesCaja_Cuadre ON Caja.DevolucionesCaja;
END;
ALTER TABLE Caja.DevolucionesCaja ALTER COLUMN IdCuadreCaja int NOT NULL;
IF @TeniaIndice = 1
    CREATE INDEX IX_DevolucionesCaja_Cuadre ON Caja.DevolucionesCaja (IdCuadreCaja)
        WITH (FILLFACTOR = 100);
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
    @SuperaLimiteMaximo bit          = NULL OUTPUT
AS
/* Devolución de cierre de una jornada a la bóveda, en una sola transacción.
   CJ-06: lo devuelto debe ser exactamente lo contado en el cuadre (SaldoFinalFisico).
   Una sola devolución por cuadre. Superar el LimiteMaximo de la bóveda es alerta, no bloqueo. */
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    DECLARE @TranInicial int = @@TRANCOUNT;
    DECLARE @Ahora datetime2 = CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time' AS datetime2);
    DECLARE @Cajero int, @AgenciaJornada char(3), @EstadoJornada varchar(20);
    DECLARE @AgenciaBoveda char(3), @EstadoBoveda char(1), @SaldoAnterior decimal(18,2), @LimiteMaximo decimal(18,2);
    DECLARE @Monto decimal(18,2), @FilasJson int, @Contado decimal(18,2), @IdFechaContable int;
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

        SELECT @Cajero = IdUsuario, @AgenciaJornada = IdAgencia, @EstadoJornada = Estado
        FROM Caja.JornadasCaja WITH (UPDLOCK, HOLDLOCK) WHERE IdJornadaCaja = @IdJornadaCaja;
        IF @Cajero IS NULL                              THROW 51104, N'La jornada de caja no existe.', 1;
        IF @EstadoJornada NOT IN ('ABIERTA', 'CERRADA') THROW 51105, N'La jornada de caja está CANCELADA.', 1;
        IF @AutorizadoPor = @Cajero                     THROW 51106, N'Doble custodia: quien recibe en bóveda no puede ser el cajero de la jornada.', 1;

        SELECT @Contado = SaldoFinalFisico, @IdFechaContable = IdFechaContable
        FROM Caja.CuadreCaja WHERE IdCuadreCaja = @IdCuadreCaja AND IdJornadaCaja = @IdJornadaCaja;
        IF @IdFechaContable IS NULL THROW 51107, N'El cuadre indicado no existe o no pertenece a la jornada.', 1;
        IF @Contado IS NULL         THROW 51111, N'El cuadre todavía no tiene el conteo físico (SaldoFinalFisico).', 1;
        IF @Monto <> @Contado       THROW 51112, N'CJ-06: lo devuelto a bóveda debe ser igual a lo contado en el cuadre.', 1;
        IF EXISTS (SELECT 1 FROM Caja.DevolucionesCaja WHERE IdCuadreCaja = @IdCuadreCaja AND Estado <> 'ANULADA')
            THROW 51113, N'El cuadre ya tiene su devolución registrada.', 1;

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

        INSERT INTO Caja.DevolucionesCaja
            (IdCuadreCaja, IdJornadaCaja, IdBovedaDestino, AutorizadoPor, Monto, FechaHora, Observacion, IdMovimientoBoveda, IdFechaContable)
        VALUES
            (@IdCuadreCaja, @IdJornadaCaja, @IdBovedaDestino, @AutorizadoPor, @Monto, @Ahora, @Observacion, @IdMovimientoBoveda, @IdFechaContable);
        SET @IdDevolucionCaja = SCOPE_IDENTITY();
        INSERT INTO Caja.DevolucionCajaDenominacion (IdDevolucionCaja, IdDenominacion, Cantidad)
        SELECT @IdDevolucionCaja, IdDenominacion, Cantidad FROM @Desglose;

        SET @SuperaLimiteMaximo = CASE WHEN @SaldoAnterior + @Monto > @LimiteMaximo THEN 1 ELSE 0 END;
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
            SELECT SUM(CASE WHEN t.Codigo = 'DEPOSITO' THEN m.Monto
                            WHEN t.Codigo = 'REVERSO_DEPOSITO' THEN -m.Monto ELSE 0 END) Dep,
                   SUM(CASE WHEN t.Codigo = 'RETIRO' THEN m.Monto ELSE 0 END) Ret,
                   SUM(CASE WHEN t.Codigo = 'PAGO' THEN m.Monto ELSE 0 END) Pag
            FROM Caja.MovimientosCaja m
            JOIN Caja.TipoMovimientoCaja t ON t.IdTipoMovimientoCaja = m.IdTipoMovimiento
            WHERE m.IdJornadaCaja = c.IdJornadaCaja
        ) mv
        OUTER APPLY (
            SELECT SUM(Monto) Dot FROM Caja.DotacionesCaja
            WHERE IdJornadaCaja = c.IdJornadaCaja AND Estado <> 'ANULADA'
              AND TipoDotacion = 'ADICIONAL'
        ) dt
        WHERE c.SaldoFinalFisico IS NOT NULL
          AND (c.TotalDepositos <> ISNULL(mv.Dep,0) OR c.TotalRetiros <> ISNULL(mv.Ret,0)
            OR c.TotalPagos <> ISNULL(mv.Pag,0) OR c.TotalDotaciones <> ISNULL(dt.Dot,0)
            OR c.TotalDevolucionesBoveda <> 0)
    )
        THROW 54001, N'Los totales del cuadre no coinciden con los movimientos de caja y las dotaciones de la jornada.', 1;
END;
GO
COMMIT TRANSACTION;
GO
