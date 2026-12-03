SET XACT_ABORT ON;
SET NOCOUNT ON;
IF DB_NAME() <> N'CooperativaDB_E7_Actual_Lab'
 OR CONVERT(int,SERVERPROPERTY('EngineEdition')) IN (5,8)
 THROW 57420, 'Solo laboratorio local de exportaciones E7.', 1;
IF NOT EXISTS (SELECT 1 FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA')
 THROW 57421, 'Falta la semilla ficticia de caja.', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo='Retiro')
    INSERT Transacciones.TipoTransaccion (CodigoTipo,Nombre,Naturaleza,AfectaSaldo)
    VALUES ('Retiro','Retiro de prueba','D',1);
IF NOT EXISTS (SELECT 1 FROM Catalogo.CodigosRespuesta WHERE CodigoRespuesta='51')
    INSERT Catalogo.CodigosRespuesta (CodigoRespuesta,Descripcion,Categoria)
    VALUES ('51','Fondos insuficientes','RechazoFondos');
IF NOT EXISTS (SELECT 1 FROM Catalogo.CodigosRespuesta WHERE CodigoRespuesta='61')
    INSERT Catalogo.CodigosRespuesta (CodigoRespuesta,Descripcion,Categoria)
    VALUES ('61','Limite de monto excedido','RechazoLimite');

IF NOT EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsiento WHERE CodigoPlantilla='RET_EFECTIVO_CAJA')
BEGIN
    DECLARE @hoy date = CONVERT(date,SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');
    IF NOT EXISTS (SELECT 1 FROM Contabilidad.ConceptoContable WHERE CodigoConcepto='RET_EFECTIVO')
        INSERT Contabilidad.ConceptoContable (CodigoConcepto,ConceptoDetalle)
        VALUES ('RET_EFECTIVO','Retiro de prueba');
    DECLARE @concepto int = (
        SELECT IdConceptoContable FROM Contabilidad.ConceptoContable WHERE CodigoConcepto='RET_EFECTIVO'
    );
    IF NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WHERE Codigo='CAJA_RETIRO')
        INSERT Contabilidad.TiposAsiento (Codigo,Nombre,Descripcion)
        VALUES ('CAJA_RETIRO','Retiro de prueba','Fixture CAJ-11');
    DECLARE @tipo int = (
        SELECT IdTipoAsiento FROM Contabilidad.TiposAsiento WHERE Codigo='CAJA_RETIRO'
    );
    INSERT Contabilidad.PlantillaAsiento
      (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,VigenciaDesde)
    VALUES ('RET_EFECTIVO_CAJA',@concepto,'CAJA',@tipo,'Retiro de prueba',1,DATEADD(day,-1,@hoy));
    DECLARE @plantilla int = SCOPE_IDENTITY();
    DECLARE @efectivo int = (
        SELECT IdCuentaContable FROM Contabilidad.CuentasContables WHERE CodigoCuenta='11010510'
    );
    INSERT Contabilidad.PlantillaAsientoDetalle
      (IdPlantillaAsiento,Orden,IdCuentaContable,TipoMovimiento,ComponenteImporte,OrigenCuenta,CodigoRol)
    VALUES (@plantilla,1,NULL,'DEBITO','PRINCIPAL','PRODUCTO','CAPITAL'),
           (@plantilla,2,@efectivo,'CREDITO','PRINCIPAL','FIJA',NULL);
END;
-- Bandera del retiro habilitada solo en el laboratorio (202612021300 la crea apagada).
IF NOT EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave='FUNCION_CAJA_RETIRO')
    INSERT Parametros.Parametro (Clave,Modulo,Descripcion,TipoDato)
    VALUES ('FUNCION_CAJA_RETIRO','Caja','Habilitación de fixture aislado','Booleano');
UPDATE v SET Valor='true'
FROM Parametros.ParametroValor v JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
WHERE p.Clave='FUNCION_CAJA_RETIRO';
INSERT Parametros.ParametroValor (IdParametro,Valor,VigenciaDesde)
SELECT IdParametro,'true','20200101' FROM Parametros.Parametro p
WHERE Clave='FUNCION_CAJA_RETIRO'
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WHERE v.IdParametro=p.IdParametro);
COMMIT;
