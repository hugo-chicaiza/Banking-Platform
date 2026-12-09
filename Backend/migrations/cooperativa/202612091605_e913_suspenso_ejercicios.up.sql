/* C08: suspensi?n y reactivaci?n con inter?s de ejercicios anteriores.
   Las plantillas ya publicadas se conservan y este bloque no activa tareas. */
SET XACT_ABORT ON;
IF DB_NAME()<>N'CooperativaDB'
   OR COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57992,'Confirme CooperativaDB para los ejercicios de E9-13.',1;
IF OBJECT_ID(N'Credito.CreditoCarteraEvento',N'U') IS NULL
    THROW 57992,'Falta la reclasificacion de cartera E9-13.',1;
IF NOT EXISTS (
    SELECT 1 FROM Contabilidad.CuentasContables
    WHERE CodigoCuenta='4703' AND EsImputable=1 AND Estado=1)
    THROW 57992,'Falta la cuenta activa e imputable 4703 del CUC.',1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF NOT EXISTS(SELECT 1 FROM Contabilidad.RolCuentaProducto WITH(UPDLOCK,HOLDLOCK)
                  WHERE CodigoRol='INTERES_EJERCICIO_ANTERIOR')
        INSERT Contabilidad.RolCuentaProducto(CodigoRol,Nombre,Descripcion,Estado)
        VALUES('INTERES_EJERCICIO_ANTERIOR',N'Inter?s de ejercicios anteriores',N'Cuenta 4703 del CUC', 'A');

    DECLARE @tipos TABLE (
        Codigo varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS PRIMARY KEY,
        Nombre varchar(80) COLLATE DATABASE_DEFAULT NOT NULL,
        Suspende bit NOT NULL
    );
    INSERT @tipos VALUES
        ('CREDITO_SUSPENSO_EJERCICIOS','Suspension de intereses de varios ejercicios',1),
        ('CREDITO_REACTIVA_EJERCICIOS','Reactivacion de intereses de varios ejercicios',0);

    INSERT Contabilidad.TiposAsiento(Codigo,Nombre,Descripcion,EsManual,Estado,RequiereAprobacion,Modulo)
    SELECT t.Codigo,t.Nombre,t.Nombre,0,'A',0,'Creditos' FROM @tipos t
    WHERE NOT EXISTS(SELECT 1 FROM Contabilidad.TiposAsiento a WITH(UPDLOCK,HOLDLOCK) WHERE a.Codigo=t.Codigo);

    INSERT Contabilidad.ConceptoContable(CodigoConcepto,ConceptoDetalle,Estado)
    SELECT t.Codigo,t.Nombre,'Activo' FROM @tipos t
    WHERE NOT EXISTS(SELECT 1 FROM Contabilidad.ConceptoContable c WITH(UPDLOCK,HOLDLOCK) WHERE c.CodigoConcepto=t.Codigo);

    DECLARE @nuevas TABLE (
        Id int PRIMARY KEY,
        Codigo varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    );
    INSERT Contabilidad.PlantillaAsiento(CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,Version,VigenciaDesde)
        OUTPUT inserted.IdPlantillaAsiento,inserted.CodigoPlantilla INTO @nuevas
    SELECT t.Codigo,c.IdConceptoContable,'CREDITO',a.IdTipoAsiento,t.Nombre,1,1,'19000101'
    FROM @tipos t
    JOIN Contabilidad.ConceptoContable c ON c.CodigoConcepto=t.Codigo AND c.Estado='Activo'
    JOIN Contabilidad.TiposAsiento a ON a.Codigo=t.Codigo AND a.Estado='A' AND a.EsManual=0
         AND a.Modulo='Creditos' AND a.RequiereAprobacion=0
    WHERE NOT EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsiento p WITH(UPDLOCK,HOLDLOCK)
                      WHERE p.CodigoPlantilla=t.Codigo);

    DECLARE @lineas TABLE (
        Orden smallint PRIMARY KEY,
        Rol varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
        Componente varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
        DebitaAlSuspender bit NOT NULL
    );
    INSERT @lineas VALUES
      (1,'INTERES_GANADO','INTERES_ACTUAL',1),
      (2,'INTERES_EJERCICIO_ANTERIOR','INTERES_ANTERIOR',1),
      (3,'INTERES_POR_COBRAR','INTERES',0),
      (4,'INTERES_SUSPENSO','INTERES',1),
      (5,'CONTRA_INTERES_SUSPENSO','INTERES',0);

    INSERT Contabilidad.PlantillaAsientoDetalle
        (IdPlantillaAsiento,Orden,TipoMovimiento,OrigenCuenta,IdCuentaContable,CodigoRol,ComponenteImporte)
    SELECT n.Id,l.Orden,CASE WHEN t.Suspende=l.DebitaAlSuspender THEN 'DEBITO' ELSE 'CREDITO' END,
           'PRODUCTO',NULL,l.Rol,l.Componente
    FROM @nuevas n JOIN @tipos t ON n.Codigo=t.Codigo CROSS JOIN @lineas l;

    IF (SELECT COUNT(*) FROM @tipos t
        JOIN Contabilidad.PlantillaAsiento p WITH (HOLDLOCK)
          ON p.CodigoPlantilla=t.Codigo AND p.Version=1 AND p.VigenciaDesde='19000101'
        JOIN Contabilidad.TiposAsiento a ON a.IdTipoAsiento=p.IdTipoAsiento
        JOIN Contabilidad.ConceptoContable c ON c.IdConceptoContable=p.IdConceptoContable
        WHERE p.Estado=1 AND p.Origen='CREDITO' AND a.Codigo=t.Codigo
          AND a.Modulo='Creditos' AND a.Estado='A' AND a.EsManual=0 AND a.RequiereAprobacion=0
          AND c.CodigoConcepto=t.Codigo AND c.Estado='Activo'
          AND 5=(SELECT COUNT(*) FROM Contabilidad.PlantillaAsientoDetalle d WHERE d.IdPlantillaAsiento=p.IdPlantillaAsiento)
          AND NOT EXISTS(SELECT 1 FROM @lineas l WHERE NOT EXISTS(
              SELECT 1 FROM Contabilidad.PlantillaAsientoDetalle d
              WHERE d.IdPlantillaAsiento=p.IdPlantillaAsiento AND d.Orden=l.Orden
                AND d.TipoMovimiento=CASE WHEN t.Suspende=l.DebitaAlSuspender THEN 'DEBITO' ELSE 'CREDITO' END
                AND d.OrigenCuenta='PRODUCTO' AND d.IdCuentaContable IS NULL
                AND d.CodigoRol=l.Rol AND d.ComponenteImporte=l.Componente)))<>2
        THROW 57992,'Las plantillas de ejercicios no coinciden con C08.',1;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
