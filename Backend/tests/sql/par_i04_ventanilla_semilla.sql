/* PAR-I04 (#872): cooperativa ficticia con una ventanilla que deposita y retira.
   La ejecuta test_par_i04_tipos_propios_sql.py sobre su base desechable, con la entidad
   ya fijada en la sesión. Parte de e7_caj09_semilla_local.sql. */
SET XACT_ABORT ON;
SET NOCOUNT ON;
IF DB_NAME() NOT LIKE N'CooperativaDB[_]ParI04[_]%'
    THROW 58729, 'Solo la base desechable de PAR-I04.', 1;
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
INSERT Caja.JornadasCaja (IdUsuario,IdCajaFisica,IdAgencia,DineroInicial,FechaHoraApertura)
    VALUES (7,@caja,'001',500,DATEADD(hour,8,CONVERT(datetime2,@hoy)));
DECLARE @jornada int = SCOPE_IDENTITY();
INSERT Boveda.Boveda (CodigoBoveda,TipoBoveda,IdAgencia,LimiteMaximo,LimiteMinimo,SaldoActual)
    VALUES ('E7LAB','General','001',5000,0,1000);
DECLARE @boveda int = SCOPE_IDENTITY();
INSERT Catalogo.Denominacion (TipoPieza,Valor,Descripcion) VALUES ('Billete',10,'Billete de prueba');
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
DECLARE @dotacion int = SCOPE_IDENTITY();
INSERT Caja.DotacionCajaDenominacion (IdDotacionCaja,IdDenominacion,Cantidad)
SELECT @dotacion,IdDenominacion,50 FROM Catalogo.Denominacion WHERE Valor=10;
INSERT Caja.InventarioJornada (IdJornadaCaja,IdDotacionInicial) VALUES (@jornada,@dotacion);

INSERT Clientes.Cliente
 (Identificacion,TipoDocumento,TipoCliente,Nombres,Apellidos,Genero,EstadoCivil,FechaNacimiento,
  TelefonoCelular,ConsentimientoDatos,FechaConsentimiento,CreadoPor,Estado)
VALUES ('E7FICTICIO','P','Natural','Cliente','De prueba','F','Soltero','19900101',
        '0000000000',1,DATEADD(day,-1,SYSUTCDATETIME()),7,'Activo');
DECLARE @cliente int = SCOPE_IDENTITY();
IF NOT EXISTS (SELECT 1 FROM Catalogo.TipoDocumentoIdentidad WHERE Codigo='PAS')
    INSERT Catalogo.TipoDocumentoIdentidad
     (Codigo,Nombre,Algoritmo,PatronCaracteres,LongitudMinima,LongitudMaxima,AplicaNatural,AplicaJuridico,
      RequierePais,RequiereVencimiento,DigitoVerificadorBloquea,PermitePrincipal,AccionAlVencer,Activo)
    VALUES ('PAS','Pasaporte','NINGUNO','ALFANUMERICO',5,20,1,0,1,1,0,1,'Avisar',1);
INSERT Clientes.ClienteDocumento
 (IdCliente,TipoDocumento,Numero,CodigoPaisEmision,FechaVencimiento,Principal,Estado)
VALUES (@cliente,'PAS','E7FICTICIO','ECU',DATEADD(year,1,@hoy),1,'REGISTRADO');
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
       ('FUNCION_CAJA_RETIRO','Caja','Habilitación de fixture aislado','Booleano'),
       ('FUNCION_TRANSACCION_REVERSO','Transacciones','Habilitación de fixture aislado','Booleano'),
       ('CAJ_MONTO_ORIGEN_FONDOS','Caja','Umbral de fixture aislado','Decimal'),
       ('CLI_EDAD_MAYORIA','Clientes','Fixture local','Entero'),
       ('CLI_EXIGE_ARCHIVOS','Clientes','Fixture local sin archivos','Booleano');
INSERT Parametros.ParametroValor (IdParametro,Valor,VigenciaDesde)
SELECT IdParametro,CASE WHEN Clave LIKE 'FUNCION[_]%' THEN 'true'
                        WHEN Clave='CAJ_MONTO_ORIGEN_FONDOS' THEN '5000'
                        WHEN Clave='CLI_EDAD_MAYORIA' THEN '18' ELSE 'false' END,DATEADD(day,-1,@hoy)
FROM Parametros.Parametro WHERE Clave IN ('FUNCION_CAJA_DEPOSITO','FUNCION_CAJA_RETIRO','FUNCION_TRANSACCION_REVERSO',
                'CAJ_MONTO_ORIGEN_FONDOS','CLI_EDAD_MAYORIA','CLI_EXIGE_ARCHIVOS');
INSERT Caja.TipoMovimientoCaja (Codigo,Descripcion,Naturaleza) VALUES
    ('DEPOSITO','Depósito en efectivo en ventanilla','I'),
    ('RETIRO','Retiro en efectivo en ventanilla','E'),
    ('PAGO','Pago recibido en efectivo','I'),
    ('REVERSO_DEPOSITO','Reverso de un depósito','E'),
    ('REVERSO_RETIRO','Reverso de un retiro','I');
INSERT Catalogo.CodigosRespuesta (CodigoRespuesta,Descripcion,Categoria) VALUES ('00','Aprobada','Aprobada'),
       ('05','Operacion rechazada','RechazoLimite'),
       ('51','Fondos insuficientes','RechazoLimite'),
       ('61','Limite de monto excedido','RechazoLimite'),
       ('65','Limite de frecuencia excedido','RechazoLimite');
INSERT Transacciones.TipoTransaccion (CodigoTipo,Nombre,Naturaleza,AfectaSaldo)
VALUES ('Deposito','Depósito','C',1),('Retiro','Retiro','D',1);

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
INSERT Contabilidad.ConceptoContable (CodigoConcepto,ConceptoDetalle)
VALUES ('DEP_EFECTIVO','Depósito de prueba'),('RET_EFECTIVO','Retiro de prueba');
INSERT Contabilidad.TiposAsiento (Codigo,Nombre,Descripcion,Modulo)
VALUES ('CAJA_DEPOSITO','Depósito de prueba','Fixture PAR-I04','Caja'),
       ('RET_EFECTIVO_CAJA','Retiro de prueba','Fixture PAR-I04','Caja');
INSERT Contabilidad.PlantillaAsiento (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,VigenciaDesde)
SELECT t.Codigo,c.IdConceptoContable,'CAJA',t.IdTipoAsiento,t.Nombre,1,DATEADD(day,-1,@hoy)
FROM Contabilidad.TiposAsiento t
JOIN Contabilidad.ConceptoContable c
  ON c.CodigoConcepto=CASE t.Codigo WHEN 'CAJA_DEPOSITO' THEN 'DEP_EFECTIVO' ELSE 'RET_EFECTIVO' END;
-- Depósito: entra efectivo y sube la obligación con el socio. Retiro: al revés.
INSERT Contabilidad.PlantillaAsientoDetalle
 (IdPlantillaAsiento,Orden,IdCuentaContable,TipoMovimiento,ComponenteImporte,OrigenCuenta,CodigoRol)
SELECT p.IdPlantillaAsiento,v.Orden,CASE v.Origen WHEN 'FIJA' THEN @efectivo END,v.Lado,'PRINCIPAL',v.Origen,
       CASE v.Origen WHEN 'PRODUCTO' THEN 'CAPITAL' END
FROM Contabilidad.PlantillaAsiento p
JOIN (VALUES ('CAJA_DEPOSITO',1,'FIJA','DEBITO'),('CAJA_DEPOSITO',2,'PRODUCTO','CREDITO'),
             ('RET_EFECTIVO_CAJA',1,'PRODUCTO','DEBITO'),('RET_EFECTIVO_CAJA',2,'FIJA','CREDITO'))
     v(Plantilla,Orden,Origen,Lado) ON v.Plantilla=p.CodigoPlantilla;
INSERT Transacciones.TipoTransaccionCanal
 (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento,CodigoMovimientoCaja,PrefijoComprobante)
VALUES ('Deposito',@canal,1,'210000','CAJA_DEPOSITO','DEPOSITO','DEP'),
       ('Retiro',@canal,1,'010000','CAJA_RETIRO','RETIRO','RET');
COMMIT;
SELECT @cuenta AS IdCuenta,@canal AS IdCanal,@jornada AS IdJornada,@cliente AS IdCliente,@sub AS IdSubProducto,
       (SELECT IdDenominacion FROM Catalogo.Denominacion WHERE Valor=10) AS IdDenominacion;
