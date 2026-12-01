/* Fixture reversible sobre el DDL restaurado. Valida la vista con tres custodios. */
SET XACT_ABORT ON;
SET NOCOUNT ON;
IF DB_NAME() <> N'CooperativaDB_E7_Institucional_Lab'
    OR CONVERT(int, SERVERPROPERTY('EngineEdition')) IN (5, 8)
    THROW 57400, 'Solo laboratorio local E7.', 1;

BEGIN TRANSACTION;
INSERT Catalogo.Paises (CodigoPais, CodigoNumerico, NombrePais) VALUES ('ECU','218','Ecuador');
INSERT Organizacion.Agencia (IdAgencia,Codigo,Nombre,TipoAgencia,Provincia,Ciudad)
    VALUES ('001','E7LAB','Agencia de prueba','Matriz','Pichincha','Quito');
INSERT Caja.CajaFisica (IdAgencia,CodigoCaja) VALUES ('001','E7LAB');
DECLARE @caja int = SCOPE_IDENTITY();
INSERT Caja.JornadasCaja (IdUsuario,IdCajaFisica,IdAgencia,DineroInicial)
    VALUES (7,@caja,'001',200);
DECLARE @jornada int = SCOPE_IDENTITY();
INSERT Boveda.Boveda (CodigoBoveda,TipoBoveda,IdAgencia,LimiteMaximo,SaldoActual)
    VALUES ('E7LAB','General','001',1000,500);
INSERT Canal.Canal (CodigoCanal,NombreCanal,Descripcion) VALUES ('E7LAB','Canal E7','Datos ficticios');
DECLARE @canal int = SCOPE_IDENTITY();
INSERT ATM.ATM (CodigoATM,CodigoAdquirente,TipoTerminal,IdCanal,IdAgencia,FechaInstalacion)
    VALUES ('E7LAB001','99999999999','ATM',@canal,'001','20261130');
DECLARE @atm int = SCOPE_IDENTITY();
INSERT Catalogo.Denominacion (TipoPieza,Valor,Descripcion) VALUES ('Billete',20,'Billete de prueba');
DECLARE @denominacion int = SCOPE_IDENTITY();
INSERT ATM.Gaveta (IdATM,NumeroGaveta,IdDenominacion,Capacidad,CantidadActual)
    VALUES (@atm,1,@denominacion,100,5);

INSERT Contabilidad.CuentasContables (CodigoCuenta,NombreCuenta,TipoCuenta,Naturaleza)
VALUES ('11010505','Boveda de prueba','ACTIVO','DEUDORA'),
       ('11010510','Caja de prueba','ACTIVO','DEUDORA'),
       ('11010515','ATM de prueba','ACTIVO','DEUDORA'),
       ('21013505','Contrapartida de prueba','PASIVO','ACREEDORA');
INSERT Contabilidad.TiposAsiento (Codigo,Nombre) VALUES ('E7LAB','Saldo inicial de prueba');
DECLARE @tipo int = SCOPE_IDENTITY();
INSERT Contabilidad.AsientoContable (NumeroAsiento,FechaAsiento,IdTipoAsiento,Origen,TotalDebito,TotalCredito,Estado,IdAgencia)
    VALUES ('E7LAB-CONCILIACION','20261130',@tipo,'CAJA',800,800,'CONTABILIZADO','001');
DECLARE @asiento int = SCOPE_IDENTITY();
INSERT Contabilidad.MovimientosContables (IdCuentaContable,IdAgencia,TipoMovimiento,Monto,IdAsientoContable)
SELECT c.IdCuentaContable,'001',d.Naturaleza,d.Monto,@asiento
FROM (VALUES ('11010505','DEBITO',500),('11010510','DEBITO',200),
             ('11010515','DEBITO',100),('21013505','CREDITO',800)) AS d(Codigo,Naturaleza,Monto)
JOIN Contabilidad.CuentasContables c ON c.CodigoCuenta=d.Codigo;

IF NOT EXISTS (
    SELECT 1 FROM Contabilidad.vw_ConciliacionEfectivo
    WHERE Bovedas=500 AND CajasAbiertas=200 AND Gavetas=100
      AND Contable=800 AND Fisico=800 AND Diferencia=0
)
    THROW 57403, 'La conciliación consolidada no corresponde a los tres custodios.', 1;
SELECT * FROM Contabilidad.vw_ConciliacionEfectivo;

INSERT Clientes.Cliente
    (Identificacion,TipoDocumento,TipoCliente,Nombres,Apellidos,Genero,EstadoCivil,
     FechaNacimiento,TelefonoCelular,Email,FechaConsentimiento,CreadoPor)
VALUES ('E7FICTICIO','P','Natural','Cliente','De prueba','F','Soltero',
        '19900101','0000000000','e7@example.invalid',SYSUTCDATETIME(),7);
DECLARE @cliente int = SCOPE_IDENTITY();
INSERT ProductosFinancieros.Producto (CodigoProducto,NombreProducto,TipoProducto)
    VALUES ('E7LAB','Ahorro de prueba','Cuenta');
DECLARE @producto int = SCOPE_IDENTITY();
INSERT Cuentas.Cuenta (NumeroCuenta,IdCliente,IdAgencia,IdProducto,TipoCuenta,Saldo,SaldoRetenido,CreadoPor)
    VALUES ('E7LAB-CUENTA',@cliente,'001',@producto,'Ahorro',20,5,7);
DECLARE @cuenta int = SCOPE_IDENTITY();
INSERT Contabilidad.FechaContable (Fecha,NumeroDiaSemana,NombreDiaSemana)
    VALUES ('20261130',1,'Lunes');
DECLARE @fecha int = SCOPE_IDENTITY();
INSERT Catalogo.CodigosRespuesta (CodigoRespuesta,Descripcion,Categoria)
    VALUES ('00','Aprobada en prueba','Aprobada');
INSERT Transacciones.Transaccion
    (NumeroComprobante,Secuencial,RegistroUnico,CodigoProcesamiento,TipoTransaccion,IdCuenta,
     IdCanal,IdAgencia,IdJornadaCaja,Monto,CreadoPor,IdFechaContable)
VALUES ('E7LAB-DEPOSITO','000001','E7LAB0000001','210000','Deposito',@cuenta,
        @canal,'001',@jornada,100,7,@fecha);
DECLARE @transaccion bigint = SCOPE_IDENTITY(), @movimiento bigint;
EXEC Cuentas.usp_AplicarMovimientoCuenta
    @IdTransaccion=@transaccion,@IdCuenta=@cuenta,@TipoMovimiento='C',@Monto=100,
    @IdFechaContable=@fecha,@IdMovimiento=@movimiento OUTPUT;
IF @@TRANCOUNT <> 1 OR @movimiento IS NULL
    THROW 57404, 'Se perdió la transacción exterior o el ID de movimiento.', 1;
IF NOT EXISTS (SELECT 1 FROM Cuentas.Cuenta WHERE IdCuenta=@cuenta AND Saldo=120 AND SaldoRetenido=5)
    OR NOT EXISTS (
        SELECT 1 FROM Cuentas.MovimientoTransaccion
        WHERE IdMovimiento=@movimiento AND IdTransaccion=@transaccion
          AND SaldoAnterior=20 AND SaldoPosterior=120 AND IdFechaContable=@fecha
    )
    THROW 57405, 'El movimiento o el saldo no corresponden al crédito de 100.', 1;

INSERT Caja.MovimientosCaja
    (IdTransaccion,IdJornadaCaja,IdAgencia,IdTipoMovimiento,Monto,IdAsientoContable,IdFechaContable)
SELECT @transaccion,@jornada,'001',IdTipoMovimientoCaja,100,@asiento,@fecha
FROM Caja.TipoMovimientoCaja WHERE Codigo='DEPOSITO' AND Naturaleza='I' AND Estado='A';
IF @@ROWCOUNT <> 1 OR NOT EXISTS (
    SELECT 1 FROM Caja.MovimientosCaja
    WHERE IdTransaccion=@transaccion AND IdAsientoContable=@asiento AND Monto=100
)
    THROW 57406, 'El movimiento de caja no conserva su vínculo contable.', 1;
BEGIN TRY
    EXEC Cuentas.usp_AplicarMovimientoCuenta
        @IdTransaccion=@transaccion,@IdCuenta=@cuenta,@TipoMovimiento='D',@Monto=116,
        @IdFechaContable=@fecha,@IdMovimiento=@movimiento OUTPUT;
    THROW 57408, 'Se permitió afectar saldo retenido.', 1;
END TRY
BEGIN CATCH
    IF ERROR_NUMBER() <> 52203 THROW;
    IF @@TRANCOUNT <> 1 THROW 57409, 'La rutina cerró la transacción exterior.', 1;
END CATCH;
ROLLBACK;
IF EXISTS (SELECT 1 FROM Transacciones.Transaccion WHERE RegistroUnico='E7LAB0000001')
    OR EXISTS (SELECT 1 FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA')
    OR EXISTS (SELECT 1 FROM Contabilidad.AsientoContable WHERE NumeroAsiento='E7LAB-CONCILIACION')
    THROW 57407, 'La prueba dejó datos después del rollback.', 1;
PRINT 'Movimiento de cuenta, saldo retenido, vínculo contable y rollback verificados.';
