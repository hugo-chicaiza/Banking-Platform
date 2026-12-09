SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57985,'Confirme CooperativaDB para E9-13.',1;
IF OBJECT_ID(N'Credito.Credito',N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.FechaContable',N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.AsientoContable',N'U') IS NULL
    THROW 57985,'Falta el esquema de credito o contabilidad.',1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'Contabilidad.TiposAsiento',N'Modulo') IS NULL
        THROW 57988,'Falta Modulo en el catalogo contable. Valide el esquema de destino.',1;
    INSERT Parametros.Parametro(Clave,Modulo,Descripcion,TipoDato,EsSensible)
    SELECT 'CRE_INICIO_DEVENGO','Creditos',N'Fecha inicial aprobada para el devengo ordinario (AAAA-MM-DD)','Texto',1
    WHERE NOT EXISTS(SELECT 1 FROM Parametros.Parametro WITH(UPDLOCK,HOLDLOCK) WHERE Clave='CRE_INICIO_DEVENGO');
    INSERT Parametros.Parametro(Clave,Modulo,Descripcion,TipoDato,ValorMinimo,EsSensible)
    SELECT DISTINCT CONCAT('CRE_DIAS_NO_DEVENGA_',UPPER(RTRIM(t.Segmento))),
           'Creditos',N'Dias para suspender el devengo del segmento','Entero',0,1
    FROM Credito.TipoCredito t
    WHERE t.Segmento IS NOT NULL AND LEN(RTRIM(t.Segmento))>0
      AND NOT EXISTS(SELECT 1 FROM Parametros.Parametro p WITH(UPDLOCK,HOLDLOCK)
                     WHERE p.Clave=CONCAT('CRE_DIAS_NO_DEVENGA_',UPPER(RTRIM(t.Segmento))) COLLATE Latin1_General_100_BIN2);
    IF OBJECT_ID(N'Credito.CreditoDevengo',N'U') IS NULL
        CREATE TABLE Credito.CreditoDevengo (
            IdCredito bigint NOT NULL REFERENCES Credito.Credito(IdCredito),
            IdFechaContable int NOT NULL REFERENCES Contabilidad.FechaContable(IdFechaContable),
            SaldoBase decimal(18,2) NOT NULL CHECK(SaldoBase>0),
            Tasa decimal(18,8) NOT NULL CHECK(Tasa>=0),
            Interes decimal(18,6) NOT NULL CHECK(Interes>=0),
            IdAsiento int NULL REFERENCES Contabilidad.AsientoContable(IdAsientoContable),
            CONSTRAINT PK_E913_Devengo PRIMARY KEY(IdCredito,IdFechaContable)
        );
    IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CreditoDevengo')
                  AND name=N'IX_E913_Devengo_Fecha')
        CREATE INDEX IX_E913_Devengo_Fecha ON Credito.CreditoDevengo(IdFechaContable,IdCredito);
    IF OBJECT_ID(N'Credito.CreditoDevengoDia',N'U') IS NULL
        CREATE TABLE Credito.CreditoDevengoDia (
            IdFechaContable int NOT NULL PRIMARY KEY REFERENCES Contabilidad.FechaContable(IdFechaContable),
            CompletadoUTC datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME()
        );

    DECLARE @codigo varchar(30)='CREDITO_INTERES_DEVENGO',
            @nombre nvarchar(100)=N'Devengo ordinario de interes de credito';
    IF NOT EXISTS(SELECT 1 FROM Contabilidad.TiposAsiento WITH(UPDLOCK,HOLDLOCK) WHERE Codigo=@codigo)
        INSERT Contabilidad.TiposAsiento(Codigo,Nombre,Descripcion,EsManual,Estado,RequiereAprobacion,Modulo)
        VALUES(@codigo,@nombre,@nombre,0,'A',0,'Creditos');
    IF NOT EXISTS(SELECT 1 FROM Contabilidad.TiposAsiento WHERE Codigo=@codigo
                  AND Modulo='Creditos' AND Estado='A' AND EsManual=0 AND RequiereAprobacion=0)
        THROW 57985,'El tipo de devengo existente no coincide con el catalogo de Creditos.',1;
    IF NOT EXISTS(SELECT 1 FROM Contabilidad.ConceptoContable WITH(UPDLOCK,HOLDLOCK) WHERE CodigoConcepto='CRE_DEVENGO')
        INSERT Contabilidad.ConceptoContable(CodigoConcepto,ConceptoDetalle,Estado)
        VALUES('CRE_DEVENGO',@nombre,'Activo');
    IF NOT EXISTS(SELECT 1 FROM Contabilidad.PlantillaAsiento WITH(UPDLOCK,HOLDLOCK) WHERE CodigoPlantilla=@codigo)
    BEGIN
        DECLARE @tipo int=(SELECT IdTipoAsiento FROM Contabilidad.TiposAsiento WHERE Codigo=@codigo AND Estado='A' AND EsManual=0);
        DECLARE @concepto int=(SELECT IdConceptoContable FROM Contabilidad.ConceptoContable WHERE CodigoConcepto='CRE_DEVENGO' AND Estado='Activo');
        IF @tipo IS NULL OR @concepto IS NULL
            THROW 57985,'Tipo o concepto de devengo inactivo.',1;
        INSERT Contabilidad.PlantillaAsiento(CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado)
        VALUES(@codigo,@concepto,'CREDITO',@tipo,@nombre,1);
        DECLARE @plantilla int=CONVERT(int,SCOPE_IDENTITY());
        INSERT Contabilidad.PlantillaAsientoDetalle
          (IdPlantillaAsiento,Orden,TipoMovimiento,OrigenCuenta,IdCuentaContable,CodigoRol,ComponenteImporte)
        VALUES(@plantilla,1,'DEBITO','PRODUCTO',NULL,'INTERES_POR_COBRAR','INTERES'),
              (@plantilla,2,'CREDITO','PRODUCTO',NULL,'INTERES_GANADO','INTERES');
    END;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
