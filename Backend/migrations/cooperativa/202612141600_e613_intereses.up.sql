SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57813,'Confirme la base destino de E6-13.',1;

BEGIN TRANSACTION;

IF OBJECT_ID(N'Cuentas.InteresDia',N'U') IS NULL
    CREATE TABLE Cuentas.InteresDia (
        Fecha date NOT NULL CONSTRAINT PK_InteresDia PRIMARY KEY,
        IdFechaContable int NOT NULL REFERENCES Contabilidad.FechaContable(IdFechaContable)
    );

IF OBJECT_ID(N'Cuentas.InteresDevengado',N'U') IS NULL
    CREATE TABLE Cuentas.InteresDevengado (
        IdCuenta int NOT NULL REFERENCES Cuentas.Cuenta(IdCuenta),
        Fecha date NOT NULL REFERENCES Cuentas.InteresDia(Fecha),
        IdCondicion int NOT NULL,
        IdSubProducto int NOT NULL,
        IdPasivo int NOT NULL REFERENCES Contabilidad.CuentasContables(IdCuentaContable),
        SaldoBase decimal(18,2) NOT NULL CHECK (SaldoBase>0),
        Tasa decimal(7,4) NOT NULL CHECK (Tasa>0 AND Tasa<=100),
        Interes decimal(24,6) NOT NULL CHECK (Interes>=0),
        Contabilizado decimal(18,2) NOT NULL CHECK (Contabilizado>=0),
        IdAsiento int NULL REFERENCES Contabilidad.AsientoContable(IdAsientoContable),
        CONSTRAINT PK_InteresDevengado PRIMARY KEY (IdCuenta,Fecha),
        CHECK (Contabilizado=0 OR IdAsiento IS NOT NULL)
    );

IF OBJECT_ID(N'Cuentas.InteresCapitalizacion',N'U') IS NULL
    CREATE TABLE Cuentas.InteresCapitalizacion (
        IdCapitalizacion bigint IDENTITY NOT NULL CONSTRAINT PK_InteresCapitalizacion PRIMARY KEY,
        IdCuenta int NOT NULL REFERENCES Cuentas.Cuenta(IdCuenta),
        FechaCorte date NOT NULL,
        IdFechaContable int NOT NULL REFERENCES Contabilidad.FechaContable(IdFechaContable),
        IdTransaccion bigint NULL REFERENCES Transacciones.Transaccion(IdTransaccion),
        IdAsiento int NOT NULL REFERENCES Contabilidad.AsientoContable(IdAsientoContable),
        Bruto decimal(18,2) NOT NULL CHECK (Bruto>0),
        Retencion decimal(18,2) NOT NULL,
        CONSTRAINT UQ_InteresCapitalizacion_Corte UNIQUE (IdCuenta,FechaCorte),
        CONSTRAINT CK_InteresCapitalizacion_Retencion CHECK (Retencion>=0 AND Retencion<=Bruto)
    );

IF OBJECT_ID(N'Cuentas.InteresCapitalizacionDetalle',N'U') IS NULL
    CREATE TABLE Cuentas.InteresCapitalizacionDetalle (
        IdCapitalizacion bigint NOT NULL REFERENCES Cuentas.InteresCapitalizacion(IdCapitalizacion),
        IdPasivo int NOT NULL REFERENCES Contabilidad.CuentasContables(IdCuentaContable),
        Monto decimal(18,2) NOT NULL CHECK (Monto>0),
        CONSTRAINT PK_InteresCapitalizacionDetalle PRIMARY KEY (IdCapitalizacion,IdPasivo)
    );

IF EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo='Pago_Interes'
    AND (Naturaleza<>'C' OR Estado<>'A' OR AfectaSaldo<>1)
)
    THROW 57813,'El tipo Pago_Interes existente es incompatible.',1;
INSERT Transacciones.TipoTransaccion (CodigoTipo,Nombre,Naturaleza,AfectaSaldo)
SELECT 'Pago_Interes',N'Pago de intereses de ahorro','C',1
WHERE NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion WITH (UPDLOCK,HOLDLOCK) WHERE CodigoTipo='Pago_Interes');

INSERT Transacciones.TipoTransaccionCanal
    (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento,CodigoMovimientoCaja,PrefijoComprobante)
SELECT 'Pago_Interes',c.IdCanal,1,'400000','CUENTAS_INTERES_CAPITALIZACION',NULL,'INT'
FROM Canal.Canal c WHERE c.CodigoCanal='SIS' AND c.Estado='A' AND c.RequiereJornadaCaja=0
AND NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal t WITH (UPDLOCK,HOLDLOCK)
                WHERE t.CodigoTipo='Pago_Interes' AND t.IdCanal=c.IdCanal);

INSERT Parametros.Parametro (Clave,Modulo,Descripcion,TipoDato,Unidad,ValorMinimo,ValorMaximo,EsSensible)
SELECT 'CTA_INTERES_RETENCION_PORCENTAJE','Cuentas',N'Retención en capitalización de ahorros','Decimal','porcentaje',0,100,1
WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro WITH (UPDLOCK,HOLDLOCK) WHERE Clave='CTA_INTERES_RETENCION_PORCENTAJE');

INSERT Parametros.ParametroValor (IdParametro,Valor,VigenciaDesde)
SELECT p.IdParametro,N'0',CONVERT(date,'19000101',112)
FROM Parametros.Parametro p WHERE p.Clave='CTA_INTERES_RETENCION_PORCENTAJE'
AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor WHERE IdParametro=p.IdParametro);

COMMIT TRANSACTION;
