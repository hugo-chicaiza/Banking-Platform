/* E9-15 #71. Traslado de provisiones con atribución a la revisión de crédito. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57999,'Confirme CooperativaDB para E9-15.',1;
IF OBJECT_ID(N'Credito.CreditoRevisionAplicada',N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoClasificacion',N'U') IS NULL
    THROW 57999,'Aplique primero E9-14 y el registro de revisión aplicada E9-15.',1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF NOT EXISTS(SELECT 1 FROM sys.check_constraints
       WHERE parent_object_id=OBJECT_ID(N'Credito.CreditoRevisionSolicitud')
         AND name=N'CK_E915_Revision_Estado' AND definition LIKE '%VENCIDA%')
    BEGIN
        ALTER TABLE Credito.CreditoRevisionSolicitud DROP CONSTRAINT CK_E915_Revision_Estado;
        ALTER TABLE Credito.CreditoRevisionSolicitud WITH CHECK ADD CONSTRAINT CK_E915_Revision_Estado
        CHECK (Estado IN ('PENDIENTE','PENDIENTE_APLICACION','RECHAZADA','APLICADA','VENCIDA'));
    END;

    IF OBJECT_ID(N'Credito.CreditoRevisionProvision',N'U') IS NULL
        CREATE TABLE Credito.CreditoRevisionProvision(
            IdRevision bigint NOT NULL CONSTRAINT PK_E915_RevisionProvision PRIMARY KEY
                REFERENCES Credito.CreditoRevisionAplicada(IdRevision),
            IdCuentaOrigen int NOT NULL REFERENCES Contabilidad.CuentasContables(IdCuentaContable),
            IdCuentaDestino int NOT NULL REFERENCES Contabilidad.CuentasContables(IdCuentaContable),
            Saldo decimal(18,2) NOT NULL CHECK(Saldo>0),
            IdAsiento int NOT NULL CONSTRAINT UQ_E915_RevisionProvision_Asiento UNIQUE
                REFERENCES Contabilidad.AsientoContable(IdAsientoContable),
            CONSTRAINT CK_E915_RevisionProvision_Cuentas CHECK(IdCuentaOrigen<>IdCuentaDestino)
        );

    IF OBJECT_ID(N'Credito.CreditoRevisionInteres',N'U') IS NULL
        CREATE TABLE Credito.CreditoRevisionInteres(
            IdRevision bigint NOT NULL CONSTRAINT PK_E915_RevisionInteres PRIMARY KEY
                REFERENCES Credito.CreditoRevisionAplicada(IdRevision),
            IdCuentaOrigen int NOT NULL REFERENCES Contabilidad.CuentasContables(IdCuentaContable),
            IdCuentaDestino int NOT NULL REFERENCES Contabilidad.CuentasContables(IdCuentaContable),
            Saldo decimal(18,2) NOT NULL CHECK(Saldo>0),
            IdAsiento int NOT NULL CONSTRAINT UQ_E915_RevisionInteres_Asiento UNIQUE
                REFERENCES Contabilidad.AsientoContable(IdAsientoContable),
            CONSTRAINT CK_E915_RevisionInteres_Cuentas CHECK(IdCuentaOrigen<>IdCuentaDestino)
        );

    DECLARE @catalogo TABLE(
        Codigo varchar(30) COLLATE DATABASE_DEFAULT PRIMARY KEY,
        Nombre varchar(80) COLLATE DATABASE_DEFAULT,
        Rol varchar(30) COLLATE DATABASE_DEFAULT,
        Origen varchar(30) COLLATE DATABASE_DEFAULT,
        Destino varchar(30) COLLATE DATABASE_DEFAULT
    );
    INSERT @catalogo VALUES
        ('CREDITO_RECL_PROVISION','Traslado de provision por revision de credito','PROVISION','PROVISION_ORIGEN','PROVISION_DESTINO'),
        ('CREDITO_RECL_INTERES','Traslado de interes por revision de credito','INTERES_POR_COBRAR','INTERES_ORIGEN','INTERES_DESTINO');

    INSERT Contabilidad.TiposAsiento(Codigo,Nombre,Descripcion,EsManual,Estado,RequiereAprobacion,Modulo)
    SELECT c.Codigo,c.Nombre,c.Nombre,0,'A',0,'Creditos' FROM @catalogo c
    WHERE NOT EXISTS(SELECT 1 FROM Contabilidad.TiposAsiento t WITH(UPDLOCK,HOLDLOCK) WHERE t.Codigo=c.Codigo);

    INSERT Contabilidad.ConceptoContable(CodigoConcepto,ConceptoDetalle,Estado)
    SELECT c.Codigo,c.Nombre,'Activo' FROM @catalogo c
    WHERE NOT EXISTS(SELECT 1 FROM Contabilidad.ConceptoContable o WITH(UPDLOCK,HOLDLOCK) WHERE o.CodigoConcepto=c.Codigo);

    IF EXISTS(
        SELECT 1 FROM @catalogo c
        LEFT JOIN Contabilidad.TiposAsiento t ON t.Codigo=c.Codigo AND t.EsManual=0 AND t.Estado='A'
              AND t.RequiereAprobacion=0 AND t.Modulo='Creditos'
        LEFT JOIN Contabilidad.ConceptoContable o ON o.CodigoConcepto=c.Codigo AND o.Estado='Activo'
        WHERE t.IdTipoAsiento IS NULL OR o.IdConceptoContable IS NULL
    ) THROW 57999,'Los tipos y conceptos de traslado no coinciden con el catálogo.',1;

    DECLARE @nuevas TABLE(Codigo varchar(30) COLLATE DATABASE_DEFAULT,IdPlantilla int);
    INSERT Contabilidad.PlantillaAsiento(CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado)
    OUTPUT inserted.CodigoPlantilla,inserted.IdPlantillaAsiento INTO @nuevas
    SELECT c.Codigo,o.IdConceptoContable,'CREDITO',t.IdTipoAsiento,c.Nombre,1
    FROM @catalogo c JOIN Contabilidad.ConceptoContable o ON o.CodigoConcepto=c.Codigo
    JOIN Contabilidad.TiposAsiento t ON t.Codigo=c.Codigo
    WHERE NOT EXISTS(SELECT 1 FROM Contabilidad.PlantillaAsiento p WITH(UPDLOCK,HOLDLOCK) WHERE p.CodigoPlantilla=c.Codigo);

    INSERT Contabilidad.PlantillaAsientoDetalle
        (IdPlantillaAsiento,Orden,TipoMovimiento,OrigenCuenta,CodigoRol,ComponenteImporte)
    SELECT p.IdPlantilla,x.Orden,x.Lado,'PRODUCTO',c.Rol,x.Rubro
    FROM @nuevas p JOIN @catalogo c ON c.Codigo=p.Codigo
    CROSS APPLY (VALUES
         (1,'DEBITO',CASE WHEN c.Rol='PROVISION' THEN c.Origen ELSE c.Destino END),
         (2,'CREDITO',CASE WHEN c.Rol='PROVISION' THEN c.Destino ELSE c.Origen END)
    ) x(Orden,Lado,Rubro);

    IF EXISTS(
        SELECT 1 FROM @catalogo c
        JOIN Contabilidad.TiposAsiento t ON t.Codigo=c.Codigo
        JOIN Contabilidad.ConceptoContable o ON o.CodigoConcepto=c.Codigo
        LEFT JOIN Contabilidad.PlantillaAsiento p ON p.CodigoPlantilla=c.Codigo AND p.Version=1
            AND p.IdTipoAsiento=t.IdTipoAsiento AND p.IdConceptoContable=o.IdConceptoContable
            AND p.Estado=1 AND p.Origen='CREDITO'
        WHERE p.IdPlantillaAsiento IS NULL OR
             (SELECT COUNT(*) FROM Contabilidad.PlantillaAsientoDetalle d WHERE d.IdPlantillaAsiento=p.IdPlantillaAsiento)<>2
          OR EXISTS(
               SELECT x.Orden,x.Lado,x.Rubro FROM (VALUES
                   (1,'DEBITO',CASE WHEN c.Rol='PROVISION' THEN c.Origen ELSE c.Destino END),
                   (2,'CREDITO',CASE WHEN c.Rol='PROVISION' THEN c.Destino ELSE c.Origen END)
               ) x(Orden,Lado,Rubro)
               EXCEPT SELECT d.Orden,d.TipoMovimiento,d.ComponenteImporte
                 FROM Contabilidad.PlantillaAsientoDetalle d
                 WHERE d.IdPlantillaAsiento=p.IdPlantillaAsiento AND d.OrigenCuenta='PRODUCTO'
                   AND d.CodigoRol=c.Rol AND d.IdCuentaContable IS NULL
          )
    ) THROW 57999,'Las plantillas de traslado no coinciden con la matriz contable.',1;

    EXEC(N'CREATE OR ALTER FUNCTION Credito.ProvisionRevisionVigente(@Fecha date)
    RETURNS TABLE AS RETURN (
        WITH Historial AS (
            SELECT p.IdCredito,p.Anio,p.Mes,p.IdCuentaProvision,p.ProvisionEjercicio+p.ProvisionAnteriores AS Saldo,
                   ROW_NUMBER() OVER(PARTITION BY p.IdCredito ORDER BY p.Anio DESC,p.Mes DESC) AS Orden
            FROM Credito.CreditoClasificacion p WITH(HOLDLOCK)
            WHERE p.Anio*12+p.Mes<=YEAR(@Fecha)*12+MONTH(@Fecha)
        )
        SELECT h.IdCredito,COALESCE(t.IdCuentaDestino,h.IdCuentaProvision) AS IdCuentaProvision,h.Saldo
        FROM Historial h
        OUTER APPLY (
            SELECT TOP(1) p.IdCuentaDestino
            FROM Credito.CreditoRevisionProvision p WITH(HOLDLOCK)
            JOIN Credito.CreditoRevisionAplicada a WITH(HOLDLOCK) ON a.IdRevision=p.IdRevision
            JOIN Credito.CreditoRevisionSolicitud r WITH(HOLDLOCK) ON r.IdRevision=a.IdRevision
            WHERE r.IdCredito=h.IdCredito AND a.FechaContable<=@Fecha
              AND YEAR(a.FechaContable)*12+MONTH(a.FechaContable)>h.Anio*12+h.Mes
            ORDER BY a.FechaContable DESC,a.IdRevision DESC
        ) t WHERE h.Orden=1
    );');
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
