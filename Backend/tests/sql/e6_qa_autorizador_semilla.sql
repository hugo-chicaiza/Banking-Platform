SET NOCOUNT ON;
CREATE TABLE Cuentas.Cuenta (
    IdCuenta int PRIMARY KEY, IdCliente int NOT NULL, IdSubProducto int NOT NULL,
    Estado varchar(20) NOT NULL, Saldo decimal(18,2) NOT NULL,
    SaldoRetenido decimal(18,2) NOT NULL, FechaApertura datetime2 NOT NULL, FechaUltimoMovimiento datetime2 NULL
);
CREATE TABLE Cuentas.MovimientoTransaccion (
    IdMovimiento bigint IDENTITY PRIMARY KEY, IdTransaccion bigint, IdCuenta int,
    TipoMovimiento varchar(1), RolCuenta varchar(7), Monto decimal(18,2),
    SaldoAnterior decimal(18,2), SaldoPosterior decimal(18,2),
    IdFechaContable int, FechaHoraSistema datetime2
);
CREATE TABLE Clientes.Cliente (IdCliente int PRIMARY KEY, Estado varchar(20) NOT NULL);
CREATE TABLE Contabilidad.FechaContable (IdFechaContable int PRIMARY KEY, Fecha date NOT NULL);
CREATE TABLE Canal.Canal (
    IdCanal int PRIMARY KEY, CodigoCanal varchar(8), Estado varchar(1), RequiereJornadaCaja bit
);
CREATE TABLE Canal.CanalCupoClienteCustom (
    IdCanalCupo int PRIMARY KEY, IdCuenta int, IdCanal int, CupoDiario decimal(18,2),
    CupoMensual decimal(18,2), MontoMaxTransaccion decimal(18,2), MaxTransaccionesDia smallint,
    Estado varchar(1), FechaVigencia date
);
CREATE TABLE ProductosFinancieros.ProductoCanalCupo (
    IdProductoCanalCupo int PRIMARY KEY, IdSubProducto int, IdCanal int, EstadoCupo varchar(1),
    CupoDiarioMaximo decimal(18,2), CupoMensualMaximo decimal(18,2), MontoMaxTransaccion decimal(18,2),
    MaxTransaccionesDia smallint, VigenciaDesde date, VigenciaHasta date
);
CREATE TABLE ProductosFinancieros.ProductoRestriccion (
    IdSubProducto int, Estado varchar(1), VigenciaDesde date, VigenciaHasta date,
    TipoRestriccion varchar(32), Dias int, Monto decimal(18,2), Descripcion nvarchar(250)
);
CREATE TABLE Transacciones.TipoTransaccion (
    CodigoTipo varchar(30) PRIMARY KEY, Naturaleza varchar(1), Estado varchar(1)
);
CREATE TABLE Transacciones.TipoTransaccionCanal (
    IdCanal int, CodigoTipo varchar(30), Permitido bit, PRIMARY KEY(IdCanal,CodigoTipo)
);
CREATE TABLE Transacciones.Transaccion (
    IdTransaccion int IDENTITY PRIMARY KEY, IdCuenta int, IdCanal int, TipoTransaccion varchar(30),
    Estado varchar(15), TipoOperacion varchar(15), IdFechaContable int,
    FechaHoraSistema datetime2, Monto decimal(18,2)
);
CREATE TABLE Transacciones.ComisionTipoTransaccion (
    IdComision int, CodigoTipoTransaccion varchar(30), IdCanal int,
    Estado varchar(1), VigenciaDesde date, VigenciaHasta date
);
CREATE TABLE Transacciones.Comisiones (
    IdComision int PRIMARY KEY, CodigoComision varchar(30), TipoCalculo varchar(10),
    MontoMinimo decimal(18,2), MontoMaximo decimal(18,2), Estado varchar(1)
);
CREATE TABLE Transacciones.ComisionValor (
    IdComision int, Valor decimal(18,2), VigenciaDesde date, VigenciaHasta date
);
CREATE TABLE Parametros.LimiteOperacion (
    IdLimiteOperacion int PRIMARY KEY, CodigoTipoTransaccion varchar(30), IdCanal int,
    GrupoID int, IdAgencia varchar(3), Estado varchar(1), VigenciaDesde date, VigenciaHasta date,
    MontoMaximoOperacion decimal(18,2), MontoMaximoDiario decimal(18,2),
    MontoRequiereAprobacion decimal(18,2)
);

INSERT Clientes.Cliente VALUES (1,'Activo'),(2,'Inactivo');
INSERT Cuentas.Cuenta (IdCuenta,IdCliente,IdSubProducto,Estado,Saldo,SaldoRetenido,FechaApertura) VALUES
    (1,1,1,'Activa',100,60,'2026-01-01'),
    (2,1,1,'Activa',1000,0,'2026-01-01'),
    (3,1,1,'Bloqueada',100,0,'2026-01-01'),
    (4,2,1,'Activa',100,0,'2026-01-01');
INSERT Contabilidad.FechaContable VALUES (1,'2026-12-01'),(2,'2026-12-02'),(3,'2026-11-30');
INSERT Canal.Canal VALUES (4,'VENT','A',1);
INSERT ProductosFinancieros.ProductoCanalCupo
VALUES (1,1,4,'A',150,230,90,10,'2026-01-01',NULL);
INSERT Canal.CanalCupoClienteCustom VALUES (1,2,4,100,150,70,8,'A','2026-12-31');
INSERT Transacciones.TipoTransaccion VALUES ('Deposito','C','A'),('Retiro','D','A');
INSERT Transacciones.TipoTransaccionCanal VALUES (4,'Deposito',1),(4,'Retiro',1);
INSERT Parametros.LimiteOperacion VALUES (1,'Retiro',4,NULL,'002','A','2026-01-01',NULL,80,150,NULL);
-- Historial sintético. La hora del sistema cruza el corte, la imputación usa el día contable.
INSERT Transacciones.Transaccion
    (IdCuenta,IdCanal,TipoTransaccion,Estado,TipoOperacion,IdFechaContable,FechaHoraSistema,Monto)
VALUES (2,4,'Retiro','Completada','Normal',1,'2026-11-30T21:00:00',60);
