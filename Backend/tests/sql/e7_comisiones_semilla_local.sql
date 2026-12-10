SET NOCOUNT ON;
IF DB_NAME() <> N'CooperativaDB_E7_Actual_Lab'
 OR CONVERT(int,SERVERPROPERTY('EngineEdition')) IN (5,8)
 THROW 57420, 'Solo laboratorio local de exportaciones E7.', 1;
IF NOT EXISTS (SELECT 1 FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA')
 THROW 57421, 'Falta la semilla ficticia de caja.', 1;

DECLARE @hoy date=CONVERT(date,SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');
DECLARE @canal int=(SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT');
DECLARE @sis int=(SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='SIS');
IF NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo='Cobro_Comision')
    INSERT Transacciones.TipoTransaccion (CodigoTipo,Nombre,Naturaleza,AfectaSaldo)
    VALUES ('Cobro_Comision','Comision ficticia de cuenta','D',1);
IF NOT EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccionCanal
    WHERE CodigoTipo='Cobro_Comision' AND IdCanal=@sis
)
    INSERT Transacciones.TipoTransaccionCanal
        (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento)
    VALUES ('Cobro_Comision',@sis,1,'990000','CUENTAS_COMISION');
IF NOT EXISTS (SELECT 1 FROM Contabilidad.ElementoCUC WHERE CodigoElemento='5')
    INSERT Contabilidad.ElementoCUC (CodigoElemento,Nombre,TipoCuenta,NaturalezaHabitual)
    VALUES ('5','Ingresos de prueba','INGRESO','ACREEDORA');
IF NOT EXISTS (SELECT 1 FROM Contabilidad.CuentasContables WHERE CodigoCuenta='54909099')
    INSERT Contabilidad.CuentasContables (CodigoCuenta,NombreCuenta,Naturaleza)
    VALUES ('54909099','Comision ficticia','ACREEDORA');
IF NOT EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsiento WHERE CodigoPlantilla='CUENTAS_COMISION')
BEGIN
    INSERT Contabilidad.ConceptoContable (CodigoConcepto,ConceptoDetalle)
    VALUES ('CUENTAS_COMISION','Comision ficticia');
    DECLARE @concepto int=SCOPE_IDENTITY();
    INSERT Contabilidad.TiposAsiento (Codigo,Nombre,Descripcion)
    VALUES ('CUENTAS_COMISION','Comision ficticia','Fixture E7-05');
    DECLARE @tipo int=SCOPE_IDENTITY();
    INSERT Contabilidad.PlantillaAsiento
        (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,VigenciaDesde)
    VALUES ('CUENTAS_COMISION',@concepto,'CUENTAS',@tipo,'Comision ficticia',1,DATEADD(day,-1,@hoy));
    DECLARE @plantilla int=SCOPE_IDENTITY();
    INSERT Contabilidad.PlantillaAsientoDetalle
        (IdPlantillaAsiento,Orden,IdCuentaContable,TipoMovimiento,ComponenteImporte,OrigenCuenta,CodigoRol)
    VALUES (@plantilla,1,NULL,'DEBITO','COMISION','PRODUCTO','CAPITAL'),
           (@plantilla,2,NULL,'CREDITO','COMISION','COMISION',NULL);
END;

IF NOT EXISTS (SELECT 1 FROM Transacciones.CategoriaServicio WHERE Codigo='E7LAB')
    INSERT Transacciones.CategoriaServicio (Codigo,Nombre,IdCuentaContable,PermiteCobro)
    SELECT 'E7LAB','Comisiones ficticias',IdCuentaContable,1
    FROM Contabilidad.CuentasContables WHERE CodigoCuenta='54909099';
-- Aislamiento: solo la comision ficticia de esta ejecucion aplica al retiro VENT.
-- Desactiva las de ejecuciones anteriores (interrumpidas o sin limpieza completa).
DECLARE @previas TABLE (IdComision int PRIMARY KEY);
INSERT @previas (IdComision)
SELECT DISTINCT c.IdComision
FROM Transacciones.Comisiones c
JOIN Transacciones.ComisionTipoTransaccion ct ON ct.IdComision = c.IdComision
WHERE c.Categoria = 'E7LAB' AND c.Descripcion = 'Fixture E7-05'
  AND ct.CodigoTipoTransaccion = 'Retiro' AND ct.IdCanal = @canal
  AND (c.Estado = 'A' OR ct.Estado = 'A');
UPDATE ct SET Estado = 'I'
FROM Transacciones.ComisionTipoTransaccion ct JOIN @previas p ON p.IdComision = ct.IdComision
WHERE ct.Estado = 'A';
UPDATE c SET Estado = 'I'
FROM Transacciones.Comisiones c JOIN @previas p ON p.IdComision = c.IdComision
WHERE c.Estado = 'A';

INSERT Transacciones.Comisiones (
    CodigoComision,TipoComision,TipoCalculo,Valor,IdCanal,Descripcion,VigenciaDesde,Estado,
    IdCuentaContableIngreso,Categoria
)
SELECT :codigo,'Retiro','Fijo',2,@canal,'Fixture E7-05',DATEADD(day,-1,@hoy),'A',
       IdCuentaContable,'E7LAB'
FROM Contabilidad.CuentasContables WHERE CodigoCuenta='54909099';
DECLARE @comision int=SCOPE_IDENTITY();
INSERT Transacciones.ComisionValor (IdComision,Valor,VigenciaDesde)
VALUES (@comision,2,DATEADD(day,-1,@hoy));
INSERT Transacciones.ComisionTipoTransaccion
    (CodigoTipoTransaccion,IdCanal,IdComision,VigenciaDesde,Estado,RegistradoPor)
VALUES ('Retiro',@canal,@comision,DATEADD(day,-1,@hoy),'A',7);
INSERT Transacciones.ExoneracionComision
    (IdComision,OperacionesGratisMes,PorcentajeExonerado,VigenciaDesde)
VALUES (@comision,2,100,DATEADD(day,-1,@hoy));
SELECT @comision;
