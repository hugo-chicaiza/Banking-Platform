/* E9-13 C08. Matriz del cobro ordinario de un crédito que no devenga.
   La contrapartida del débito se resuelve por el canal de cobro. El ingreso
   y la liberación de cuentas de orden pertenecen al mismo asiento reversible.
   No sustituye la plantilla CREDITO_PAGO ni habilita tareas. */
SET XACT_ABORT ON;
IF DB_NAME()<>N'CooperativaDB'
   OR COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57991,'Confirme CooperativaDB para la recuperacion E9-13.',1;
IF OBJECT_ID(N'Credito.CreditoCarteraEvento',N'U') IS NULL
    THROW 57991,'Aplique primero la reclasificacion E9-13.',1;
IF COL_LENGTH(N'Contabilidad.TiposAsiento',N'Modulo') IS NULL
   OR COL_LENGTH(N'Contabilidad.TiposAsiento',N'RequiereAprobacion') IS NULL
    THROW 57991,'Falta el esquema vigente del catalogo de tipos de asiento.',1;

BEGIN TRY
    BEGIN TRANSACTION;
    DECLARE @codigo varchar(30)='CREDITO_PAGO_SUSPENDIDO',
            @nombre varchar(80)='Cobro de cartera de credito que no devenga',
            @id_tipo int,
            @id_concepto int,
            @id_plantilla int;
    IF NOT EXISTS (
        SELECT 1 FROM Contabilidad.TiposAsiento WITH (UPDLOCK,HOLDLOCK) WHERE Codigo=@codigo
    )
        INSERT Contabilidad.TiposAsiento
            (Codigo,Nombre,Descripcion,EsManual,Estado,RequiereAprobacion,Modulo)
        VALUES (@codigo,@nombre,@nombre,0,'A',0,'Creditos');
    SELECT @id_tipo=IdTipoAsiento
    FROM Contabilidad.TiposAsiento WITH (UPDLOCK,HOLDLOCK)
    WHERE Codigo=@codigo AND EsManual=0 AND Estado='A' AND RequiereAprobacion=0 AND Modulo='Creditos';

    IF NOT EXISTS (
        SELECT 1 FROM Contabilidad.ConceptoContable WITH (UPDLOCK,HOLDLOCK) WHERE CodigoConcepto=@codigo
    )
        INSERT Contabilidad.ConceptoContable(CodigoConcepto,ConceptoDetalle,Estado)
        VALUES (@codigo,@nombre,'Activo');
    SELECT @id_concepto=IdConceptoContable
    FROM Contabilidad.ConceptoContable WITH (UPDLOCK,HOLDLOCK)
    WHERE CodigoConcepto=@codigo AND Estado='Activo';

    IF @id_tipo IS NULL OR @id_concepto IS NULL
        THROW 57991,'El tipo o concepto de cobro en suspenso es incompatible.',1;
    IF NOT EXISTS (
        SELECT 1 FROM Contabilidad.PlantillaAsiento WITH (UPDLOCK,HOLDLOCK) WHERE CodigoPlantilla=@codigo
    )
    BEGIN
        INSERT Contabilidad.PlantillaAsiento
            (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,Version,VigenciaDesde)
        VALUES (@codigo,@id_concepto,'CREDITO',@id_tipo,@nombre,1,1,'19000101');
        SET @id_plantilla=CONVERT(int,SCOPE_IDENTITY());
    END;

    DECLARE @matriz TABLE (
        Orden smallint NOT NULL PRIMARY KEY,
        Lado varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
        Origen varchar(15) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
        Rol varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
        Componente varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    );
    INSERT @matriz VALUES
        (1,'DEBITO','CONTRAPRODUCTO','CAPITAL','TOTAL'),
        (2,'CREDITO','PRODUCTO','CARTERA','PRINCIPAL'),
        (3,'CREDITO','PRODUCTO','INTERES_GANADO','INTERES'),
        (4,'CREDITO','PRODUCTO','SEGUROS_POR_PAGAR','SEGUROS'),
        (5,'CREDITO','PRODUCTO','IMPUESTOS_POR_PAGAR','IMPUESTOS'),
        (6,'CREDITO','PRODUCTO','INTERES_MORA','MORA'),
        (7,'DEBITO','PRODUCTO','CONTRA_INTERES_SUSPENSO','INTERES_SUSPENSO'),
        (8,'CREDITO','PRODUCTO','INTERES_SUSPENSO','INTERES_SUSPENSO');

    IF @id_plantilla IS NOT NULL
        INSERT Contabilidad.PlantillaAsientoDetalle
            (IdPlantillaAsiento,Orden,TipoMovimiento,OrigenCuenta,IdCuentaContable,CodigoRol,ComponenteImporte)
        SELECT @id_plantilla,Orden,Lado,Origen,NULL,Rol,Componente FROM @matriz;

    SET @id_plantilla=NULL;
    SELECT @id_plantilla=IdPlantillaAsiento
    FROM Contabilidad.PlantillaAsiento WITH (UPDLOCK,HOLDLOCK)
    WHERE CodigoPlantilla=@codigo AND Version=1 AND VigenciaDesde='19000101'
      AND Origen='CREDITO' AND IdTipoAsiento=@id_tipo AND IdConceptoContable=@id_concepto;
    IF @id_plantilla IS NULL OR EXISTS (
        SELECT Orden,Lado,Origen,Rol,Componente FROM @matriz
        EXCEPT
        SELECT Orden,TipoMovimiento,OrigenCuenta,CodigoRol,ComponenteImporte
        FROM Contabilidad.PlantillaAsientoDetalle
        WHERE IdPlantillaAsiento=@id_plantilla AND IdCuentaContable IS NULL
    ) OR (SELECT COUNT(*) FROM Contabilidad.PlantillaAsientoDetalle
          WHERE IdPlantillaAsiento=@id_plantilla)<>(SELECT COUNT(*) FROM @matriz)
        THROW 57991,'La plantilla de cobro en suspenso no coincide con la matriz C08.',1;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
