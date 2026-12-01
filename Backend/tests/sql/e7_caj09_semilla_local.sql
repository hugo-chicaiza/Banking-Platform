SET XACT_ABORT ON;
SET NOCOUNT ON;
IF DB_NAME() <> N'CooperativaDB_E7_Actual_Lab'
 OR CONVERT(int,SERVERPROPERTY('EngineEdition')) IN (5,8)
 THROW 57420, 'Solo laboratorio local de exportaciones E7.', 1;
IF EXISTS (SELECT 1 FROM Organizacion.Agencia)
 THROW 57421, 'Semilla reservada a una importación sin agencias.', 1;
BEGIN TRANSACTION;
DECLARE @hoy date = CONVERT(date,SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');
INSERT Catalogo.Paises (CodigoPais,CodigoNumerico,NombrePais) VALUES ('ECU','218','Ecuador');
INSERT Catalogo.Ciudad (CodigoPais,Nombre,Provincia) VALUES ('ECU','Ciudad de prueba','Provincia de prueba');
DECLARE @ciudad int = SCOPE_IDENTITY();
INSERT Organizacion.Entidad
    (IdEntidad,RUC,RazonSocial,TipoOrganizacion,FechaConstitucion,RepresentanteLegal,IdentificacionRepresentante,ModificadoPor)
VALUES (1,'0000000000001','Cooperativa ficticia','Cooperativa','20000101','Persona ficticia','0000000000',7);
INSERT Organizacion.Agencia (IdAgencia,Codigo,TipoAgencia,IdCiudad,IdEntidad)
    VALUES ('001','E7LAB','Matriz',@ciudad,1);
INSERT Caja.CajaFisica (IdAgencia,CodigoCaja) VALUES ('001','E7LAB');
DECLARE @caja int = SCOPE_IDENTITY();
INSERT Caja.JornadasCaja (IdUsuario,IdCajaFisica,IdAgencia,DineroInicial) VALUES (7,@caja,'001',500);
DECLARE @jornada int = SCOPE_IDENTITY();
INSERT Boveda.Boveda (CodigoBoveda,TipoBoveda,IdAgencia,LimiteMaximo,LimiteMinimo,SaldoActual)
    VALUES ('E7LAB','General','001',5000,0,1000);
DECLARE @boveda int = SCOPE_IDENTITY();
INSERT Catalogo.Denominacion (TipoPieza,Valor,Descripcion) VALUES ('Billete',10,'Billete de prueba');
DECLARE @denominacion int = SCOPE_IDENTITY();
INSERT Canal.Canal (CodigoCanal,NombreCanal,Descripcion) VALUES ('VENT','Ventanilla de prueba','Ventanilla');
DECLARE @canal int = SCOPE_IDENTITY();
INSERT Contabilidad.FechaContable (Fecha,NumeroDiaSemana,NombreDiaSemana)
SELECT DATEADD(day,n,@hoy), (DATEDIFF(day,CONVERT(date,'19000101'),DATEADD(day,n,@hoy))%7)+1,
       CHOOSE((DATEDIFF(day,CONVERT(date,'19000101'),DATEADD(day,n,@hoy))%7)+1,
        N'Lunes',N'Martes',N'Miércoles',N'Jueves',N'Viernes',N'Sábado',N'Domingo')
FROM (VALUES(0),(1),(2),(3),(4)) v(n);
INSERT Contabilidad.PeriodoContable (Anio,Mes)
SELECT DISTINCT Anio, Mes FROM Contabilidad.FechaContable;
DECLARE @fecha int = (SELECT IdFechaContable FROM Contabilidad.FechaContable WHERE Fecha=@hoy);
INSERT Boveda.MovimientoBoveda
    (IdBoveda,TipoMovimiento,Naturaleza,Monto,SaldoAnterior,SaldoPosterior,AutorizadoPor,IdUsuarioMovimiento,IdFechaContable)
VALUES (@boveda,'DotacionCaja','E',500,1500,1000,9,7,@fecha);
DECLARE @movimiento bigint = SCOPE_IDENTITY();
INSERT Caja.DotacionesCaja (IdJornadaCaja,IdBoveda,AutorizadoPor,Monto,TipoDotacion,IdMovimientoBoveda,IdFechaContable)
    VALUES (@jornada,@boveda,9,500,'INICIAL',@movimiento,@fecha);

INSERT Clientes.Cliente
 (Identificacion,TipoDocumento,TipoCliente,Nombres,Apellidos,Genero,EstadoCivil,FechaNacimiento,
  TelefonoCelular,ConsentimientoDatos,FechaConsentimiento,CreadoPor,Estado)
VALUES ('E7FICTICIO','P','Natural','Cliente','De prueba','F','Soltero','19900101',
        '0000000000',1,DATEADD(day,-1,SYSUTCDATETIME()),7,'Activo');
DECLARE @cliente int = SCOPE_IDENTITY();
INSERT Clientes.RiesgoCliente
 (IdCliente,NivelRiesgoLAFT,EsPEP,ResultadoEvaluacion,FechaEvaluacion,Evaluador,TieneAntecedentes,EsVigente,VigenteHasta)
VALUES (@cliente,'Bajo',0,'Aprobado',DATEADD(day,-1,SYSUTCDATETIME()),7,0,1,DATEADD(day,30,@hoy));
INSERT ProductosFinancieros.TipoProducto (IdTipoProducto,Codigo,Nombre,GeneraNumeroCuenta)
    VALUES (1,'AHORRO','Ahorro de prueba',1);
INSERT ProductosFinancieros.Producto (CodigoProducto,NombreProducto,TipoProducto,IdTipoProducto,TipoCuenta,PermiteOperacionesPresenciales,Estado,EstadoProducto)
    VALUES ('E7LAB','Producto de prueba','Cuenta',1,'Ahorro',1,'A','Activo');
DECLARE @producto int = SCOPE_IDENTITY();
INSERT ProductosFinancieros.SubProducto (IdProducto,CodigoSubProducto,NombreSubProducto,Estado,EstadoSubProducto)
    VALUES (@producto,'E7LAB','Subproducto de prueba','A','Activo');
DECLARE @sub int = SCOPE_IDENTITY();
INSERT Cuentas.Cuenta (NumeroCuenta,IdCliente,IdAgencia,IdProducto,IdSubProducto,Estado,CreadoPor,MontoAperturaAplicado)
    VALUES ('E7LAB-CUENTA',@cliente,'001',@producto,@sub,'PendienteDeposito',7,20);
DECLARE @cuenta int = SCOPE_IDENTITY();
INSERT ProductosFinancieros.ProductoCanalCupo
 (IdCanal,IdSubProducto,CupoDiarioMaximo,CupoMensualMaximo,MontoMaxTransaccion,MaxTransaccionesDia,VigenciaDesde)
VALUES (@canal,@sub,1000,10000,500,10,DATEADD(day,-1,@hoy));

INSERT Parametros.Parametro (Clave,Modulo,Descripcion,TipoDato)
VALUES ('FUNCION_CAJA_DEPOSITO','Caja','Habilitación de fixture aislado','Booleano'),
       ('CLI_EXIGE_ARCHIVOS','Clientes','Fixture local sin archivos','Booleano');
INSERT Parametros.ParametroValor (IdParametro,Valor,VigenciaDesde)
SELECT IdParametro,CASE Clave WHEN 'FUNCION_CAJA_DEPOSITO' THEN 'true' ELSE 'false' END,DATEADD(day,-1,@hoy)
FROM Parametros.Parametro WHERE Clave IN ('FUNCION_CAJA_DEPOSITO','CLI_EXIGE_ARCHIVOS');
INSERT Caja.TipoMovimientoCaja (Codigo,Descripcion,Naturaleza) VALUES
    ('DEPOSITO','Depósito en efectivo en ventanilla','I'),
    ('RETIRO','Retiro en efectivo en ventanilla','E'),
    ('PAGO','Pago recibido en efectivo','I'),
    ('REVERSO_DEPOSITO','Reverso de un depósito','E');
INSERT Catalogo.CodigosRespuesta (CodigoRespuesta,Descripcion,Categoria) VALUES ('00','Aprobada','Aprobada'),
       ('05','Operacion rechazada','RechazoLimite'),
       ('51','Fondos insuficientes','RechazoLimite'),
       ('61','Limite de monto excedido','RechazoLimite'),
       ('65','Limite de frecuencia excedido','RechazoLimite');
INSERT Transacciones.TipoTransaccion (CodigoTipo,Nombre,Naturaleza,AfectaSaldo)
VALUES ('Deposito','Depósito','C',1);

INSERT Contabilidad.ElementoCUC (CodigoElemento,Nombre,TipoCuenta,NaturalezaHabitual)
VALUES ('1','Activo','ACTIVO','DEUDORA'),('2','Pasivo','PASIVO','ACREEDORA');
INSERT Contabilidad.CuentasContables (CodigoCuenta,NombreCuenta,Naturaleza)
VALUES ('11010510','Caja de prueba','DEUDORA'),('21013505','Capital de prueba','ACREEDORA');
DECLARE @efectivo int=(SELECT IdCuentaContable FROM Contabilidad.CuentasContables WHERE CodigoCuenta='11010510');
DECLARE @capital int=(SELECT IdCuentaContable FROM Contabilidad.CuentasContables WHERE CodigoCuenta='21013505');
INSERT Contabilidad.RolCuentaProducto (CodigoRol,Nombre) VALUES ('CAPITAL','Capital');
INSERT Contabilidad.ClaseCuentaProducto (IdTipoProducto,CodigoRol,CuentaBase,Nivel,Obligatorio,Orden)
VALUES (1,'CAPITAL','210135','TIPO',1,1);
DECLARE @clase int = SCOPE_IDENTITY();
INSERT Contabilidad.CuentaProducto (IdClase,IdCuentaContable,VigenciaDesde)
VALUES (@clase,@capital,DATEADD(day,-1,@hoy));
INSERT Contabilidad.ConceptoContable (CodigoConcepto,ConceptoDetalle) VALUES ('DEP_EFECTIVO','Depósito de prueba');
DECLARE @concepto int = SCOPE_IDENTITY();
INSERT Contabilidad.TiposAsiento (Codigo,Nombre,Descripcion)
VALUES ('CAJA_DEPOSITO','Depósito de prueba','Fixture CAJ-09');
DECLARE @tipoAsiento int = SCOPE_IDENTITY();
INSERT Contabilidad.PlantillaAsiento (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,VigenciaDesde)
VALUES ('CAJA_DEPOSITO',@concepto,'CAJA',@tipoAsiento,'Depósito de prueba',1,DATEADD(day,-1,@hoy));
DECLARE @plantilla int = SCOPE_IDENTITY();
INSERT Contabilidad.PlantillaAsientoDetalle
 (IdPlantillaAsiento,Orden,IdCuentaContable,TipoMovimiento,ComponenteImporte,OrigenCuenta,CodigoRol)
VALUES (@plantilla,1,@efectivo,'DEBITO','PRINCIPAL','FIJA',NULL),
       (@plantilla,2,NULL,'CREDITO','PRINCIPAL','PRODUCTO','CAPITAL');
COMMIT;
SELECT @cuenta AS IdCuenta,@canal AS IdCanal,@jornada AS IdJornada,@denominacion AS IdDenominacion;
