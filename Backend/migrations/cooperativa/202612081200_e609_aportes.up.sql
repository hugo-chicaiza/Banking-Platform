SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57791,'Confirme la base destino de E6-09.',1;

BEGIN TRANSACTION;
IF OBJECT_ID('Contabilidad.AprobacionEstados','U') IS NULL
    CREATE TABLE Contabilidad.AprobacionEstados (
        AnioEjercicio smallint NOT NULL CONSTRAINT PK_AprobacionEstados PRIMARY KEY,
        FechaAprobacion date NOT NULL,
        RegistradoPor int NOT NULL,
        FechaRegistro datetime2(7) NOT NULL CONSTRAINT DF_AprobacionEstados_Fecha DEFAULT SYSUTCDATETIME(),
        CONSTRAINT CK_AprobacionEstados_Ejercicio CHECK (
            AnioEjercicio BETWEEN 2000 AND 2100 AND YEAR(FechaAprobacion)>AnioEjercicio)
    );

IF OBJECT_ID('Cuentas.RedencionAportes','U') IS NULL
    CREATE TABLE Cuentas.RedencionAportes (
        IdRedencion bigint IDENTITY NOT NULL CONSTRAINT PK_RedencionAportes PRIMARY KEY,
        IdCuenta int NOT NULL CONSTRAINT FK_RedencionAportes_Cuenta REFERENCES Cuentas.Cuenta(IdCuenta),
        IdSolicitud bigint NOT NULL CONSTRAINT UQ_RedencionAportes_Solicitud UNIQUE,
        Causa varchar(24) NOT NULL,
        MontoAportes decimal(18,2) NOT NULL,
        MontoDeudas decimal(18,2) NOT NULL,
        MontoNeto AS CONVERT(decimal(18,2),CASE WHEN MontoAportes>=MontoDeudas THEN MontoAportes-MontoDeudas ELSE 0 END) PERSISTED,
        MontoPagado decimal(18,2) NOT NULL CONSTRAINT DF_RedencionAportes_Pagado DEFAULT 0,
        FechaAprobacion date NOT NULL,
        CONSTRAINT UQ_RedencionAportes_Cuenta UNIQUE (IdCuenta),
        CONSTRAINT CK_RedencionAportes_Causa CHECK (Causa IN ('RetiroVoluntario','Fallecimiento','Exclusion','PerdidaPersonalidad')),
        CONSTRAINT CK_RedencionAportes_Montos CHECK (MontoAportes>0 AND MontoDeudas>=0 AND MontoPagado>=0 AND MontoPagado<=MontoNeto)
    );

IF OBJECT_ID('Cuentas.AsignacionRedencion','U') IS NULL
    CREATE TABLE Cuentas.AsignacionRedencion (
        IdRedencion bigint NOT NULL CONSTRAINT FK_AsignacionRedencion_Redencion REFERENCES Cuentas.RedencionAportes(IdRedencion),
        Anio smallint NOT NULL,
        MontoAsignado decimal(18,2) NOT NULL,
        MontoPagado decimal(18,2) NOT NULL CONSTRAINT DF_AsignacionRedencion_Pagado DEFAULT 0,
        CONSTRAINT PK_AsignacionRedencion PRIMARY KEY (Anio,IdRedencion),
        CONSTRAINT CK_AsignacionRedencion_Montos CHECK (MontoAsignado>=0 AND MontoPagado>=0 AND MontoPagado<=MontoAsignado)
    );

IF OBJECT_ID('Cuentas.PagoRedencion','U') IS NULL
    CREATE TABLE Cuentas.PagoRedencion (
        IdTransaccion bigint NOT NULL CONSTRAINT PK_PagoRedencion PRIMARY KEY
            CONSTRAINT FK_PagoRedencion_Transaccion REFERENCES Transacciones.Transaccion(IdTransaccion),
        IdRedencion bigint NOT NULL CONSTRAINT FK_PagoRedencion_Redencion REFERENCES Cuentas.RedencionAportes(IdRedencion),
        Anio smallint NOT NULL,
        Monto decimal(18,2) NOT NULL CONSTRAINT CK_PagoRedencion_Monto CHECK (Monto>0)
    );

INSERT Parametros.Parametro (Clave,Modulo,Descripcion,TipoDato,Unidad,ValorMinimo,ValorMaximo,EsSensible)
SELECT v.Clave,'Cuentas',v.Descripcion,v.TipoDato,v.Unidad,v.Minimo,v.Maximo,1
FROM (VALUES ('CTA_APORTE_TOPE_PORCENTAJE',N'Tope individual de aportes sobre el último cierre mensual','Decimal','porcentaje',0,100),
             ('CTA_REDENCION_TOPE_ANUAL_PORCENTAJE',N'Tope anual de redenciones por retiro voluntario','Decimal','porcentaje',0,100),
             ('CTA_REDENCION_TOPE_ACTIVO',N'Aplicar el tope anual de redenciones por retiro voluntario','Booleano',NULL,NULL,NULL),
             ('CTA_SUBPRODUCTOS_REQUIEREN_CERTIFICADOS',N'Códigos de subproducto que requieren certificados de aportación','Lista',NULL,NULL,NULL))
     AS v(Clave,Descripcion,TipoDato,Unidad,Minimo,Maximo)
WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro p WITH (UPDLOCK,HOLDLOCK) WHERE p.Clave=v.Clave);

INSERT Parametros.ParametroValor (IdParametro,Valor,VigenciaDesde)
SELECT p.IdParametro,v.Valor,CONVERT(date,'19000101',112)
FROM (VALUES ('CTA_APORTE_TOPE_PORCENTAJE',N'5'),('CTA_REDENCION_TOPE_ANUAL_PORCENTAJE',N'5'),
             ('CTA_REDENCION_TOPE_ACTIVO',N'true'),('CTA_SUBPRODUCTOS_REQUIEREN_CERTIFICADOS',N'[]')) AS v(Clave,Valor)
JOIN Parametros.Parametro p ON p.Clave=v.Clave
WHERE NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor x WITH (UPDLOCK,HOLDLOCK) WHERE x.IdParametro=p.IdParametro);

IF EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccion
    WHERE CodigoTipo IN ('Aporte_Certificado','Redencion_Certificado')
      AND (AfectaSaldo<>1 OR Estado<>'A' OR Naturaleza IS NULL OR
           Naturaleza<>CASE WHEN CodigoTipo='Aporte_Certificado' THEN 'C' ELSE 'D' END)
)
    THROW 57791,'Los tipos de transacción de aportes existentes son incompatibles.',1;
INSERT Transacciones.TipoTransaccion (CodigoTipo,Nombre,Naturaleza,AfectaSaldo)
SELECT v.Tipo,v.Nombre,v.Naturaleza,1
FROM (VALUES ('Aporte_Certificado',N'Aporte a certificados de aportación','C'),
             ('Redencion_Certificado',N'Redención de certificados de aportación','D')) v(Tipo,Nombre,Naturaleza)
WHERE NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion t WITH (UPDLOCK,HOLDLOCK) WHERE t.CodigoTipo=v.Tipo);

IF NOT EXISTS (SELECT 1 FROM Canal.Canal WHERE CodigoCanal='SIS' AND Estado='A' AND RequiereJornadaCaja=0)
    THROW 57791,'Falta el canal SIS activo.',1;
INSERT Transacciones.TipoTransaccionCanal
    (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento,CodigoMovimientoCaja,PrefijoComprobante)
SELECT 'Redencion_Certificado',c.IdCanal,1,'400000','APORTE_REDENCION_AHORRO',NULL,'RED'
FROM Canal.Canal c
WHERE c.CodigoCanal='SIS' AND c.Estado='A' AND NOT EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccionCanal t WITH (UPDLOCK,HOLDLOCK)
    WHERE t.CodigoTipo='Redencion_Certificado' AND t.IdCanal=c.IdCanal
);
COMMIT TRANSACTION;
