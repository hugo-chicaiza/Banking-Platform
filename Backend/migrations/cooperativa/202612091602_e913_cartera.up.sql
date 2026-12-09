SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'')<>DB_NAME()
    THROW 57987,'Confirme CooperativaDB para la cartera E9-13.',1;
IF OBJECT_ID(N'Credito.CreditoDevengo',N'U') IS NULL
    THROW 57987,'Aplique primero 202612091600_e913_devengo.',1;
BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'Contabilidad.TiposAsiento',N'Modulo') IS NULL
        THROW 57988,'Falta Modulo en el catalogo contable. Valide el esquema de destino.',1;
    IF COL_LENGTH(N'Credito.CreditoDevengo',N'InteresContabilizado') IS NULL
        ALTER TABLE Credito.CreditoDevengo ADD InteresContabilizado decimal(18,2) NULL;
    IF OBJECT_ID(N'Credito.CreditoCarteraEvento',N'U') IS NULL
        CREATE TABLE Credito.CreditoCarteraEvento (
            IdCredito bigint NOT NULL REFERENCES Credito.Credito(IdCredito),
            IdFechaContable int NOT NULL REFERENCES Contabilidad.FechaContable(IdFechaContable),
            Suspendida bit NOT NULL,
            Capital decimal(18,2) NOT NULL CHECK(Capital>=0),
            InteresSuspenso decimal(18,2) NOT NULL CHECK(InteresSuspenso>=0),
            IdAsientoCartera int NULL REFERENCES Contabilidad.AsientoContable(IdAsientoContable),
            IdAsientoInteres int NULL REFERENCES Contabilidad.AsientoContable(IdAsientoContable),
            CONSTRAINT PK_E913_CarteraEvento PRIMARY KEY(IdCredito,IdFechaContable)
        );
    DECLARE @tipos TABLE (Codigo varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS PRIMARY KEY, Nombre nvarchar(100) COLLATE DATABASE_DEFAULT);
    INSERT @tipos VALUES ('CREDITO_RECLASIFICACION',N'Reclasificacion de cartera de credito'),
                         ('CREDITO_SUSPENSO',N'Suspension del interes ordinario de credito'),
                         ('CREDITO_REACTIVA_INTERES',N'Reactivacion del interes ordinario de credito');
    INSERT Contabilidad.TiposAsiento(Codigo,Nombre,Descripcion,EsManual,Estado,RequiereAprobacion,Modulo)
    SELECT t.Codigo,t.Nombre,t.Nombre,0,'A',0,'Creditos' FROM @tipos t
    WHERE NOT EXISTS(SELECT 1 FROM Contabilidad.TiposAsiento a WITH(UPDLOCK,HOLDLOCK) WHERE a.Codigo=t.Codigo);
    IF EXISTS(SELECT 1 FROM @tipos t WHERE NOT EXISTS (
              SELECT 1 FROM Contabilidad.TiposAsiento a WHERE a.Codigo=t.Codigo
                  AND a.Modulo='Creditos' AND a.Estado='A' AND a.EsManual=0 AND a.RequiereAprobacion=0))
        THROW 57987,'Un tipo de cartera existente no coincide con el catalogo de Creditos.',1;
    INSERT Contabilidad.ConceptoContable(CodigoConcepto,ConceptoDetalle,Estado)
    SELECT t.Codigo,t.Nombre,'Activo' FROM @tipos t
    WHERE NOT EXISTS(SELECT 1 FROM Contabilidad.ConceptoContable a WITH(UPDLOCK,HOLDLOCK) WHERE a.CodigoConcepto=t.Codigo);
    DECLARE @nuevas TABLE (Id int PRIMARY KEY,Codigo varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS);
    INSERT Contabilidad.PlantillaAsiento(CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado)
        OUTPUT inserted.IdPlantillaAsiento,inserted.CodigoPlantilla INTO @nuevas
    SELECT t.Codigo,c.IdConceptoContable,'CREDITO',a.IdTipoAsiento,t.Nombre,1
    FROM @tipos t JOIN Contabilidad.ConceptoContable c ON c.CodigoConcepto=t.Codigo AND c.Estado='Activo'
    JOIN Contabilidad.TiposAsiento a ON a.Codigo=t.Codigo AND a.Estado='A' AND a.EsManual=0
    WHERE NOT EXISTS(SELECT 1 FROM Contabilidad.PlantillaAsiento p WITH(UPDLOCK,HOLDLOCK) WHERE p.CodigoPlantilla=t.Codigo);
    INSERT Contabilidad.PlantillaAsientoDetalle
        (IdPlantillaAsiento,Orden,TipoMovimiento,OrigenCuenta,IdCuentaContable,CodigoRol,ComponenteImporte)
    SELECT n.Id,l.Orden,l.Lado,'PRODUCTO',NULL,l.Rol,l.Componente
    FROM @nuevas n JOIN (VALUES
        ('CREDITO_RECLASIFICACION',1,'DEBITO','CARTERA','CAPITAL_DESTINO'),
        ('CREDITO_RECLASIFICACION',2,'CREDITO','CARTERA','CAPITAL_ORIGEN'),
        ('CREDITO_SUSPENSO',1,'DEBITO','INTERES_GANADO','INTERES'),
        ('CREDITO_SUSPENSO',2,'CREDITO','INTERES_POR_COBRAR','INTERES'),
        ('CREDITO_SUSPENSO',3,'DEBITO','INTERES_SUSPENSO','INTERES'),
        ('CREDITO_SUSPENSO',4,'CREDITO','CONTRA_INTERES_SUSPENSO','INTERES'),
        ('CREDITO_REACTIVA_INTERES',1,'CREDITO','INTERES_GANADO','INTERES'),
        ('CREDITO_REACTIVA_INTERES',2,'DEBITO','INTERES_POR_COBRAR','INTERES'),
        ('CREDITO_REACTIVA_INTERES',3,'CREDITO','INTERES_SUSPENSO','INTERES'),
        ('CREDITO_REACTIVA_INTERES',4,'DEBITO','CONTRA_INTERES_SUSPENSO','INTERES')
    ) l(Codigo,Orden,Lado,Rol,Componente) ON l.Codigo=n.Codigo;
    IF EXISTS(SELECT 1 FROM @tipos t WHERE NOT EXISTS (
              SELECT 1 FROM Contabilidad.PlantillaAsiento p
              JOIN Contabilidad.TiposAsiento a ON a.IdTipoAsiento=p.IdTipoAsiento
              JOIN Contabilidad.ConceptoContable c ON c.IdConceptoContable=p.IdConceptoContable
              WHERE p.CodigoPlantilla=t.Codigo AND a.Codigo=t.Codigo AND c.CodigoConcepto=t.Codigo
                AND p.Origen='CREDITO' AND p.Estado=1 AND c.Estado='Activo'
                AND (SELECT COUNT(*) FROM Contabilidad.PlantillaAsientoDetalle l
                     WHERE l.IdPlantillaAsiento=p.IdPlantillaAsiento)=
                    CASE WHEN t.Codigo='CREDITO_RECLASIFICACION' THEN 2 ELSE 4 END))
        THROW 57987,'Falta una plantilla activa y completa de cartera. Revise el catalogo existente.',1;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
