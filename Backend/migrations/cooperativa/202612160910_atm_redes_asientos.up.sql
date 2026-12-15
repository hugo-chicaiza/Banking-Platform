/* E10-04 (#507) · Tipos de asiento y plantillas de redes de pago (CooperativaDB).
   RED_CONSUMO_PROPIO, RED_CONSUMO_AJENO y RED_LIQUIDACION (el tipo RED_COMISION ya existe).
   Las plantillas se siembran en la versión 1, vigente, igual que las de E9-13 y E4-09;
   cualquier ajuste del contador se hace con una nueva versión por el flujo de E4-01
   (crear, enviar y aprobar con otra persona). Cuentas fijas: 16909005 por cobrar a redes,
   25909010 por pagar a redes, 11010515 efectivo del cajero, 549005 servicio con cargo
   máximo. El banco de la liquidación se resuelve por el rol BANCO (CONTRAPRODUCTO).
   No se crea la fila 'OTRO' en ProductosFinancieros.Red: esa tabla alimenta el alta de
   productos de tarjeta y una red genérica no es una marca emisora (ver el informe). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58410, 'Confirme CooperativaDB para E10-04.', 1;
IF DB_NAME() <> N'CooperativaDB' THROW 58410, 'La migracion requiere CooperativaDB.', 1;
IF COL_LENGTH(N'Contabilidad.TiposAsiento', N'Modulo') IS NULL
   OR OBJECT_ID(N'Contabilidad.PlantillaAsientoDetalle', N'U') IS NULL
    THROW 58411, 'Falta el catalogo contable.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    DECLARE @Cuentas table (Codigo varchar(10) COLLATE SQL_Latin1_General_CP1_CI_AS PRIMARY KEY, Id int NOT NULL);
    INSERT @Cuentas
    SELECT CodigoCuenta, IdCuentaContable FROM Contabilidad.CuentasContables
    WHERE CodigoCuenta IN ('16909005', '25909010', '11010515', '549005')
      AND Estado = 1 AND EsImputable = 1;
    IF (SELECT COUNT(*) FROM @Cuentas) <> 4
        THROW 58413, 'Faltan cuentas contables de redes o estan inactivas/no imputables.', 1;

    DECLARE @Tipos table (Codigo varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS PRIMARY KEY, Nombre nvarchar(100) COLLATE SQL_Latin1_General_CP1_CI_AS);
    INSERT @Tipos VALUES
        ('RED_CONSUMO_PROPIO', N'Consumo de tarjeta propia en otra entidad'),
        ('RED_CONSUMO_AJENO', N'Consumo de tarjeta ajena en cajero propio'),
        ('RED_LIQUIDACION', N'Liquidación neta con la red de pago');

    DECLARE @codigo varchar(30), @nombre nvarchar(100);
    DECLARE tipos CURSOR LOCAL FAST_FORWARD FOR SELECT Codigo, Nombre FROM @Tipos;
    OPEN tipos;
    FETCH NEXT FROM tipos INTO @codigo, @nombre;
    WHILE @@FETCH_STATUS = 0
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WITH (UPDLOCK, HOLDLOCK)
                       WHERE Codigo = @codigo)
            INSERT Contabilidad.TiposAsiento
                (Codigo, Nombre, Descripcion, EsManual, Estado, RequiereAprobacion, Modulo)
            VALUES (@codigo, @nombre, @nombre, 0, 'A', 0, 'ATM');
        IF NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WHERE Codigo = @codigo
                       AND Modulo = 'ATM' AND Estado = 'A' AND EsManual = 0)
            THROW 58414, 'Un tipo de asiento de redes existe con otra definicion.', 1;
        IF NOT EXISTS (SELECT 1 FROM Contabilidad.ConceptoContable WITH (UPDLOCK, HOLDLOCK)
                       WHERE CodigoConcepto = @codigo)
            INSERT Contabilidad.ConceptoContable (CodigoConcepto, ConceptoDetalle, Estado)
            VALUES (@codigo, @nombre, 'Activo');
        FETCH NEXT FROM tipos INTO @codigo, @nombre;
    END;
    CLOSE tipos;
    DEALLOCATE tipos;

    /* Detalle: (plantilla, orden, lado, origen, cuenta fija | rol, componente) */
    DECLARE @Detalle table (
        Plantilla varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS, Orden smallint, Lado varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS, Origen varchar(15) COLLATE SQL_Latin1_General_CP1_CI_AS,
        CodigoCuenta varchar(10) COLLATE SQL_Latin1_General_CP1_CI_AS NULL, Rol varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NULL, Componente varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS
    );
    INSERT @Detalle VALUES
        ('RED_CONSUMO_PROPIO', 1, 'DEBITO', 'PRODUCTO', NULL, 'CAPITAL', 'PRINCIPAL'),
        ('RED_CONSUMO_PROPIO', 2, 'CREDITO', 'FIJA', '25909010', NULL, 'PRINCIPAL'),
        ('RED_CONSUMO_AJENO', 1, 'DEBITO', 'FIJA', '16909005', NULL, 'PRINCIPAL'),
        ('RED_CONSUMO_AJENO', 2, 'CREDITO', 'FIJA', '11010515', NULL, 'PRINCIPAL'),
        ('RED_CONSUMO_AJENO', 3, 'DEBITO', 'FIJA', '16909005', NULL, 'COMISION'),
        ('RED_CONSUMO_AJENO', 4, 'CREDITO', 'FIJA', '549005', NULL, 'COMISION'),
        ('RED_LIQUIDACION', 1, 'DEBITO', 'FIJA', '25909010', NULL, 'PAGAR'),
        ('RED_LIQUIDACION', 2, 'CREDITO', 'FIJA', '16909005', NULL, 'COBRAR'),
        ('RED_LIQUIDACION', 3, 'DEBITO', 'CONTRAPRODUCTO', NULL, 'BANCO', 'BANCO_ENTRADA'),
        ('RED_LIQUIDACION', 4, 'CREDITO', 'CONTRAPRODUCTO', NULL, 'BANCO', 'BANCO_SALIDA');

    DECLARE @plantilla varchar(30), @tipo int, @concepto int, @id int;
    DECLARE plantillas CURSOR LOCAL FAST_FORWARD FOR SELECT DISTINCT Plantilla FROM @Detalle;
    OPEN plantillas;
    FETCH NEXT FROM plantillas INTO @plantilla;
    WHILE @@FETCH_STATUS = 0
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsiento WITH (UPDLOCK, HOLDLOCK)
                       WHERE CodigoPlantilla = @plantilla)
        BEGIN
            SELECT @tipo = IdTipoAsiento, @nombre = Nombre
            FROM Contabilidad.TiposAsiento WHERE Codigo = @plantilla;
            SELECT @concepto = IdConceptoContable FROM Contabilidad.ConceptoContable
            WHERE CodigoConcepto = @plantilla AND Estado = 'Activo';
            IF @tipo IS NULL OR @concepto IS NULL
                THROW 58414, 'Tipo o concepto de redes inactivo.', 1;
            INSERT Contabilidad.PlantillaAsiento
                (CodigoPlantilla, IdConceptoContable, Origen, IdTipoAsiento, Nombre, Estado)
            VALUES (@plantilla, @concepto, 'ATM', @tipo, @nombre, 1);
            SET @id = CONVERT(int, SCOPE_IDENTITY());
            INSERT Contabilidad.PlantillaAsientoDetalle
                (IdPlantillaAsiento, Orden, TipoMovimiento, OrigenCuenta, IdCuentaContable,
                 CodigoRol, ComponenteImporte)
            SELECT @id, d.Orden, d.Lado, d.Origen, c.Id, d.Rol, d.Componente
            FROM @Detalle AS d LEFT JOIN @Cuentas AS c ON c.Codigo = d.CodigoCuenta
            WHERE d.Plantilla = @plantilla;
        END;
        FETCH NEXT FROM plantillas INTO @plantilla;
    END;
    CLOSE plantillas;
    DEALLOCATE plantillas;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
