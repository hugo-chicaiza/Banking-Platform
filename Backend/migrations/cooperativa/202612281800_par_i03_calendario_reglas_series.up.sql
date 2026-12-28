-- multientidad: una-vez
-- PAR-I03.1 (#866): feriados por ciudad, reglas de calendario por subproducto y series
-- de índices. Ver docs/PAR-I03-calendario-reglas-series.md.
SET NOCOUNT ON;
SET XACT_ABORT ON;

IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57971, N'Confirme la base destino de PAR-I03.', 1;
IF (SELECT COUNT(*) FROM sys.security_policies
    WHERE is_enabled=1 AND object_id IN (OBJECT_ID(N'Aislamiento.Entidad_Contabilidad'),
        OBJECT_ID(N'Aislamiento.Entidad_Parametros'),
        OBJECT_ID(N'Aislamiento.Entidad_ProductosFinancieros'))) <> 3
    THROW 57972, N'Se requiere el aislamiento activo en Contabilidad, Parametros y ProductosFinancieros.', 1;
IF NOT EXISTS (
    SELECT 1 FROM sys.security_predicates
    WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Contabilidad')
      AND target_object_id=OBJECT_ID(N'Contabilidad.Feriado') AND predicate_type_desc='FILTER')
    THROW 57972, N'Contabilidad.Feriado debe tener su filtro por entidad.', 1;
-- La referencia compuesta impide apuntar al subproducto de otra entidad
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes AS i
    WHERE i.object_id=OBJECT_ID(N'ProductosFinancieros.SubProducto') AND i.is_unique=1 AND i.has_filter=0
      AND (SELECT STRING_AGG(CONVERT(nvarchar(max), c.name), N',') WITHIN GROUP (ORDER BY c.name)
           FROM sys.index_columns AS ic
           JOIN sys.columns AS c ON c.object_id=ic.object_id AND c.column_id=ic.column_id
           WHERE ic.object_id=i.object_id AND ic.index_id=i.index_id AND ic.is_included_column=0
          )=N'IdEntidad,IdSubProducto')
    THROW 57973, N'SubProducto debe tener una clave única por IdSubProducto e IdEntidad.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    -- 1. Feriados por ciudad ---------------------------------------------------------
    DECLARE @feriado int = OBJECT_ID(N'Contabilidad.Feriado');

    -- El mismo feriado puede regir en varias ciudades; los nacionales (IdCiudad nulo)
    -- siguen siendo únicos por nombre y fecha
    DECLARE @restriccion bit, @filtrado bit, @unico bit, @columnas nvarchar(max);
    SELECT @restriccion=i.is_unique_constraint, @filtrado=i.has_filter, @unico=i.is_unique,
           @columnas=(SELECT STRING_AGG(CONVERT(nvarchar(max), c.name), N',') WITHIN GROUP (ORDER BY c.name)
                      FROM sys.index_columns AS ic
                      JOIN sys.columns AS c ON c.object_id=ic.object_id AND c.column_id=ic.column_id
                      WHERE ic.object_id=i.object_id AND ic.index_id=i.index_id AND ic.is_included_column=0)
    FROM sys.indexes AS i
    WHERE i.object_id=@feriado AND i.name=N'UQ_Feriado_Nombre_Desde';

    IF @columnas IS NULL OR @unico=0 OR @filtrado=1
       OR @columnas NOT IN (N'FechaDesde,IdEntidad,Nombre', N'FechaDesde,IdCiudad,IdEntidad,Nombre')
        THROW 57974, N'UQ_Feriado_Nombre_Desde no tiene la definición esperada; revísela antes de continuar.', 1;
    IF @columnas=N'FechaDesde,IdEntidad,Nombre'
    BEGIN
        IF @restriccion=1
        BEGIN
            ALTER TABLE Contabilidad.Feriado DROP CONSTRAINT UQ_Feriado_Nombre_Desde;
            ALTER TABLE Contabilidad.Feriado ADD CONSTRAINT UQ_Feriado_Nombre_Desde
                UNIQUE (IdEntidad, Nombre, FechaDesde, IdCiudad);
            EXEC sys.sp_addextendedproperty @name=N'par_i03_ampliada', @value=1,
                @level0type=N'SCHEMA', @level0name=N'Contabilidad', @level1type=N'TABLE',
                @level1name=N'Feriado', @level2type=N'CONSTRAINT', @level2name=N'UQ_Feriado_Nombre_Desde';
        END
        ELSE
        BEGIN
            DROP INDEX UQ_Feriado_Nombre_Desde ON Contabilidad.Feriado;
            CREATE UNIQUE INDEX UQ_Feriado_Nombre_Desde
                ON Contabilidad.Feriado (IdEntidad, Nombre, FechaDesde, IdCiudad);
            EXEC sys.sp_addextendedproperty @name=N'par_i03_ampliada', @value=1,
                @level0type=N'SCHEMA', @level0name=N'Contabilidad', @level1type=N'TABLE',
                @level1name=N'Feriado', @level2type=N'INDEX', @level2name=N'UQ_Feriado_Nombre_Desde';
        END;
    END;

    -- El ámbito queda explícito; la definición anterior se guarda para la reversión
    IF NOT EXISTS (
        SELECT 1 FROM sys.extended_properties AS p
        JOIN sys.check_constraints AS k ON k.object_id=p.major_id
        WHERE p.class=1 AND p.name=N'par_i03_anterior'
          AND k.parent_object_id=@feriado AND k.name=N'CK_Feriado_Ambito')
    BEGIN
        DECLARE @anterior nvarchar(3750) = (
            SELECT CONVERT(nvarchar(3750), definition) FROM sys.check_constraints
            WHERE parent_object_id=@feriado AND name=N'CK_Feriado_Ambito');
        IF @anterior IS NULL
            THROW 57974, N'No se encontró CK_Feriado_Ambito o no se puede leer su definición.', 1;

        -- Sin el filtro, la revisión ve los feriados de todas las entidades. La tabla
        -- queda bloqueada y el filtro vuelve antes de confirmar
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
            DROP FILTER PREDICATE ON Contabilidad.Feriado;');
        IF EXISTS (
            SELECT 1 FROM Contabilidad.Feriado
            WHERE NOT ((FestivaNacional=1 AND FestivaLocal=0 AND IdCiudad IS NULL)
                    OR (FestivaNacional=0 AND FestivaLocal=1 AND IdCiudad IS NOT NULL)))
            THROW 57975, N'Hay feriados que no son ni nacionales sin ciudad ni locales con ciudad; corríjalos antes.', 1;
        ALTER TABLE Contabilidad.Feriado DROP CONSTRAINT CK_Feriado_Ambito;
        ALTER TABLE Contabilidad.Feriado WITH CHECK ADD CONSTRAINT CK_Feriado_Ambito CHECK (
            (FestivaNacional=1 AND FestivaLocal=0 AND IdCiudad IS NULL)
            OR (FestivaNacional=0 AND FestivaLocal=1 AND IdCiudad IS NOT NULL));
        EXEC sys.sp_addextendedproperty @name=N'par_i03_anterior', @value=@anterior,
            @level0type=N'SCHEMA', @level0name=N'Contabilidad', @level1type=N'TABLE',
            @level1name=N'Feriado', @level2type=N'CONSTRAINT', @level2name=N'CK_Feriado_Ambito';
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Contabilidad.Feriado;');
    END;

    -- 2. Reglas y series --------------------------------------------------------------
    DECLARE @tablas TABLE (
        Politica nvarchar(260) COLLATE DATABASE_DEFAULT NOT NULL,
        Nombre nvarchar(260) COLLATE DATABASE_DEFAULT NOT NULL PRIMARY KEY);
    INSERT @tablas VALUES
        (N'Aislamiento.Entidad_ProductosFinancieros', N'ProductosFinancieros.SubProductoCalendario'),
        (N'Aislamiento.Entidad_Parametros', N'Parametros.SerieIndice'),
        (N'Aislamiento.Entidad_Parametros', N'Parametros.SerieIndiceValor');
    DECLARE @existentes int = (SELECT COUNT(*) FROM @tablas WHERE OBJECT_ID(Nombre, N'U') IS NOT NULL);
    IF @existentes NOT IN (0, 3)
        THROW 57976, N'La estructura de PAR-I03 está incompleta; revísela antes de continuar.', 1;

    IF @existentes=0
    BEGIN
        -- Sin fila rige lo de siempre: 360 días, meses completos y sin mover fechas.
        -- Vale la última regla iniciada y, si se corrige la de una misma fecha, la revisión
        -- más alta; las anteriores quedan como historial
        CREATE TABLE ProductosFinancieros.SubProductoCalendario (
            IdEntidad smallint NOT NULL CONSTRAINT DF_SubProductoCalendario_IdEntidad
                DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
            IdSubProductoCalendario int IDENTITY(1,1) NOT NULL,
            IdSubProducto int NOT NULL,
            Desplazamiento varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL
                CONSTRAINT DF_SubProductoCalendario_Desplazamiento DEFAULT ('NINGUNO'),
            BaseDias smallint NOT NULL CONSTRAINT DF_SubProductoCalendario_BaseDias DEFAULT (360),
            ConteoMeses varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL
                CONSTRAINT DF_SubProductoCalendario_ConteoMeses DEFAULT ('COMPLETOS'),
            VigenciaDesde date NOT NULL,
            Revision smallint NOT NULL CONSTRAINT DF_SubProductoCalendario_Revision DEFAULT (1),
            IdSolicitud bigint NULL,
            CreadoPor varchar(64) COLLATE Latin1_General_100_BIN2 NULL,
            FechaCreacion datetime2(3) NOT NULL
                CONSTRAINT DF_SubProductoCalendario_FechaCreacion DEFAULT (SYSUTCDATETIME()),
            CONSTRAINT PK_SubProductoCalendario PRIMARY KEY (IdEntidad, IdSubProductoCalendario),
            CONSTRAINT UQ_SubProductoCalendario_Vigencia UNIQUE
                (IdEntidad, IdSubProducto, VigenciaDesde, Revision),
            CONSTRAINT FK_SubProductoCalendario_SubProducto FOREIGN KEY (IdSubProducto, IdEntidad)
                REFERENCES ProductosFinancieros.SubProducto (IdSubProducto, IdEntidad),
            CONSTRAINT CK_SubProductoCalendario_Desplazamiento
                CHECK (Desplazamiento IN ('NINGUNO','SIGUIENTE','ANTERIOR')),
            CONSTRAINT CK_SubProductoCalendario_Revision CHECK (Revision > 0),
            CONSTRAINT CK_SubProductoCalendario_BaseDias CHECK (BaseDias IN (360,365)),
            CONSTRAINT CK_SubProductoCalendario_ConteoMeses CHECK (ConteoMeses IN ('COMPLETOS','REALES'))
        );

        CREATE TABLE Parametros.SerieIndice (
            IdEntidad smallint NOT NULL CONSTRAINT DF_SerieIndice_IdEntidad
                DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
            IdSerie int IDENTITY(1,1) NOT NULL,
            Codigo varchar(30) COLLATE Latin1_General_100_BIN2 NOT NULL,
            Nombre nvarchar(120) NOT NULL,
            Unidad varchar(12) COLLATE Latin1_General_100_BIN2 NOT NULL,
            Periodicidad varchar(12) COLLATE Latin1_General_100_BIN2 NOT NULL,
            Fuente nvarchar(200) NOT NULL,
            CreadoPor varchar(64) COLLATE Latin1_General_100_BIN2 NULL,
            FechaCreacion datetime2(3) NOT NULL
                CONSTRAINT DF_SerieIndice_FechaCreacion DEFAULT (SYSUTCDATETIME()),
            CONSTRAINT PK_SerieIndice PRIMARY KEY (IdEntidad, IdSerie),
            CONSTRAINT UQ_SerieIndice_Codigo UNIQUE (IdEntidad, Codigo),
            CONSTRAINT CK_SerieIndice_Codigo CHECK (LEN(Codigo)>0 AND Codigo NOT LIKE '%[^A-Z0-9_]%'),
            CONSTRAINT CK_SerieIndice_Nombre CHECK (LEN(TRIM(Nombre))>0),
            CONSTRAINT CK_SerieIndice_Fuente CHECK (LEN(TRIM(Fuente))>0),
            CONSTRAINT CK_SerieIndice_Unidad CHECK (Unidad IN ('PORCENTAJE','INDICE')),
            CONSTRAINT CK_SerieIndice_Periodicidad
                CHECK (Periodicidad IN ('DIARIA','SEMANAL','MENSUAL','TRIMESTRAL','SEMESTRAL','ANUAL'))
        );

        -- Corregir un valor agrega otra revisión de la misma fecha; vale la más alta
        CREATE TABLE Parametros.SerieIndiceValor (
            IdEntidad smallint NOT NULL CONSTRAINT DF_SerieIndiceValor_IdEntidad
                DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
            IdSerie int NOT NULL,
            Fecha date NOT NULL,
            Revision smallint NOT NULL CONSTRAINT DF_SerieIndiceValor_Revision DEFAULT (1),
            Valor decimal(18,8) NOT NULL,
            CreadoPor varchar(64) COLLATE Latin1_General_100_BIN2 NULL,
            FechaCreacion datetime2(3) NOT NULL
                CONSTRAINT DF_SerieIndiceValor_FechaCreacion DEFAULT (SYSUTCDATETIME()),
            CONSTRAINT PK_SerieIndiceValor PRIMARY KEY (IdEntidad, IdSerie, Fecha, Revision),
            CONSTRAINT CK_SerieIndiceValor_Revision CHECK (Revision > 0),
            CONSTRAINT FK_SerieIndiceValor_Serie FOREIGN KEY (IdEntidad, IdSerie)
                REFERENCES Parametros.SerieIndice (IdEntidad, IdSerie)
        );

        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia', @level0type=N'SCHEMA',
            @level0name=N'ProductosFinancieros', @level1type=N'TABLE', @level1name=N'SubProductoCalendario';
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia', @level0type=N'SCHEMA',
            @level0name=N'Parametros', @level1type=N'TABLE', @level1name=N'SerieIndice';
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia', @level0type=N'SCHEMA',
            @level0name=N'Parametros', @level1type=N'TABLE', @level1name=N'SerieIndiceValor';

        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_ProductosFinancieros
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON ProductosFinancieros.SubProductoCalendario,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON ProductosFinancieros.SubProductoCalendario;');
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Parametros
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Parametros.SerieIndice,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Parametros.SerieIndice,
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Parametros.SerieIndiceValor,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Parametros.SerieIndiceValor;');
    END;

    -- Solo lectura y alta: el historial no se corrige ni se borra desde la aplicación
    IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
        EXEC(N'GRANT SELECT, INSERT ON OBJECT::ProductosFinancieros.SubProductoCalendario TO multientidad_aplicacion;
              GRANT SELECT, INSERT ON OBJECT::Parametros.SerieIndice TO multientidad_aplicacion;
              GRANT SELECT, INSERT ON OBJECT::Parametros.SerieIndiceValor TO multientidad_aplicacion;');

    -- 3. Comprobación final -----------------------------------------------------------
    INSERT @tablas VALUES (N'Aislamiento.Entidad_Contabilidad', N'Contabilidad.Feriado');
    IF EXISTS (
        SELECT 1 FROM @tablas AS t
        WHERE (SELECT COUNT(DISTINCT p.predicate_type_desc) FROM sys.security_predicates AS p
               JOIN sys.security_policies AS s ON s.object_id=p.object_id AND s.is_enabled=1
               WHERE p.object_id=OBJECT_ID(t.Politica) AND p.target_object_id=OBJECT_ID(t.Nombre)
                 AND p.operation IS NULL AND p.predicate_type_desc IN ('FILTER','BLOCK')) <> 2)
        THROW 57976, N'Falta el aislamiento por entidad en una tabla de PAR-I03.', 1;
    IF NOT EXISTS (
        SELECT 1 FROM sys.check_constraints
        WHERE parent_object_id=@feriado AND name=N'CK_Feriado_Ambito'
          AND is_disabled=0 AND is_not_trusted=0)
        THROW 57976, N'CK_Feriado_Ambito no quedó vigente.', 1;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
