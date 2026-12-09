/* E9-14. Provisi?n mensual y plantilla C09. No activa tareas ni registra provisiones. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57995,'Confirme CooperativaDB para la provision mensual.',1;
IF COL_LENGTH(N'Contabilidad.TiposAsiento',N'Modulo') IS NULL
   OR COL_LENGTH(N'Contabilidad.TiposAsiento',N'RequiereAprobacion') IS NULL
    THROW 57995,'Falta el catalogo vigente de tipos de asiento.',1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID(N'Credito.CreditoClasificacion',N'U') IS NULL
        CREATE TABLE Credito.CreditoClasificacion(
            IdCredito bigint NOT NULL REFERENCES Credito.Credito(IdCredito),
            Anio smallint NOT NULL CHECK(Anio>=1900),
            Mes tinyint NOT NULL CHECK(Mes BETWEEN 1 AND 12),
            DiasMora smallint NOT NULL CHECK(DiasMora>=0),
            Categoria varchar(3) NOT NULL,
            CapitalCorte decimal(18,2) NOT NULL CHECK(CapitalCorte>=0),
            PorcentajeProvision decimal(5,2) NOT NULL CHECK(PorcentajeProvision BETWEEN 0 AND 100),
            ProvisionEjercicio decimal(18,2) NOT NULL CHECK(ProvisionEjercicio>=0),
            ProvisionAnteriores decimal(18,2) NOT NULL CHECK(ProvisionAnteriores>=0),
            IdCuentaProvision int NOT NULL REFERENCES Contabilidad.CuentasContables(IdCuentaContable),
            IdAsiento int NULL REFERENCES Contabilidad.AsientoContable(IdAsientoContable),
            CONSTRAINT PK_E914_Clasificacion PRIMARY KEY(IdCredito,Anio,Mes)
        );
    IF OBJECT_ID(N'Credito.CreditoCorteMensual',N'U') IS NULL
        CREATE TABLE Credito.CreditoCorteMensual(
            Anio smallint NOT NULL CHECK(Anio>=1900),
            Mes tinyint NOT NULL CHECK(Mes BETWEEN 1 AND 12),
            IdFechaContable int NOT NULL REFERENCES Contabilidad.FechaContable(IdFechaContable),
            Creditos int NOT NULL CHECK(Creditos>=0),
            GruposBandas int NOT NULL CHECK(GruposBandas>=0),
            CONSTRAINT PK_E914_CorteMensual PRIMARY KEY(Anio,Mes)
        );
    IF NOT EXISTS(SELECT 1 FROM Contabilidad.RolCuentaProducto WITH(UPDLOCK,HOLDLOCK)
                  WHERE CodigoRol='RECUPERACION_PROVISION')
        INSERT Contabilidad.RolCuentaProducto(CodigoRol,Nombre,Descripcion,Estado)
        VALUES('RECUPERACION_PROVISION',N'Recuperaci?n de provisiones',N'CUC 560410', 'A');
    DECLARE @codigo varchar(30)='CREDITO_PROVISION',
            @nombre varchar(80)='Ajuste de provision de cartera de credito';
    IF NOT EXISTS(SELECT 1 FROM Contabilidad.TiposAsiento WITH(UPDLOCK,HOLDLOCK) WHERE Codigo=@codigo)
        INSERT Contabilidad.TiposAsiento(Codigo,Nombre,Descripcion,EsManual,Estado,RequiereAprobacion,Modulo)
        VALUES(@codigo,@nombre,@nombre,0,'A',0,'Creditos');
    IF NOT EXISTS(SELECT 1 FROM Contabilidad.ConceptoContable WITH(UPDLOCK,HOLDLOCK) WHERE CodigoConcepto=@codigo)
        INSERT Contabilidad.ConceptoContable(CodigoConcepto,ConceptoDetalle,Estado)
        VALUES(@codigo,@nombre,'Activo');

    DECLARE @tipo int=(SELECT IdTipoAsiento FROM Contabilidad.TiposAsiento
                       WHERE Codigo=@codigo AND EsManual=0 AND Estado='A' AND Modulo='Creditos' AND RequiereAprobacion=0),
            @concepto int=(SELECT IdConceptoContable FROM Contabilidad.ConceptoContable
                           WHERE CodigoConcepto=@codigo AND Estado='Activo');
    IF @tipo IS NULL OR @concepto IS NULL
        THROW 57995,'El catalogo existente de provision requiere conciliacion.',1;
    DECLARE @lineas TABLE(
        Orden smallint PRIMARY KEY,
        Lado varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
        Rol varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
        Componente varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    );
    INSERT @lineas VALUES
        (1,'DEBITO','GASTO_PROVISION','AUMENTO'),
        (2,'CREDITO','PROVISION','AUMENTO'),
        (3,'DEBITO','PROVISION','REBAJA'),
        (4,'CREDITO','GASTO_PROVISION','LIBERACION_EJERCICIO'),
        (5,'CREDITO','RECUPERACION_PROVISION','RECUPERACION_ANTERIORES');
    IF NOT EXISTS(SELECT 1 FROM Contabilidad.PlantillaAsiento WITH(UPDLOCK,HOLDLOCK) WHERE CodigoPlantilla=@codigo)
    BEGIN
        INSERT Contabilidad.PlantillaAsiento(CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado)
        VALUES(@codigo,@concepto,'CREDITO',@tipo,@nombre,1);
        DECLARE @nueva int=CONVERT(int,SCOPE_IDENTITY());
        INSERT Contabilidad.PlantillaAsientoDetalle
            (IdPlantillaAsiento,Orden,TipoMovimiento,OrigenCuenta,IdCuentaContable,CodigoRol,ComponenteImporte)
        SELECT @nueva,Orden,Lado,'PRODUCTO',NULL,Rol,Componente FROM @lineas;
    END;
    DECLARE @plantilla int=(SELECT IdPlantillaAsiento FROM Contabilidad.PlantillaAsiento
        WHERE CodigoPlantilla=@codigo AND Version=1 AND IdTipoAsiento=@tipo
          AND IdConceptoContable=@concepto AND Estado=1 AND Origen='CREDITO');
    IF @plantilla IS NULL OR EXISTS(
        SELECT Orden,Lado,Rol,Componente FROM @lineas
        EXCEPT SELECT Orden,TipoMovimiento,CodigoRol,ComponenteImporte
               FROM Contabilidad.PlantillaAsientoDetalle
               WHERE IdPlantillaAsiento=@plantilla AND OrigenCuenta='PRODUCTO' AND IdCuentaContable IS NULL
    ) OR (SELECT COUNT(*) FROM Contabilidad.PlantillaAsientoDetalle WHERE IdPlantillaAsiento=@plantilla)<>5
        THROW 57995,'La plantilla existente no coincide con la matriz de provision.',1;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
