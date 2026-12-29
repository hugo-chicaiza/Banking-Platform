-- multientidad: una-vez
-- PAR-I03 (#865): feriados nacionales e índices oficiales comunes a todas las
-- cooperativas. Se aplica con la aplicación que ya los conoce desplegada: la anterior no
-- podría registrar un feriado nacional. Ver docs/PAR-I03-calendario-reglas-series.md.
SET NOCOUNT ON;
SET XACT_ABORT ON;

IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58071, N'Confirme la base destino de los datos comunes de PAR-I03.', 1;
IF OBJECT_ID(N'Parametros.SerieIndice', N'U') IS NULL
    THROW 58072, N'Aplique antes 202612281800_par_i03_calendario_reglas_series.', 1;
IF (SELECT COUNT(DISTINCT p.predicate_type_desc) FROM sys.security_predicates AS p
    JOIN sys.security_policies AS s ON s.object_id=p.object_id AND s.is_enabled=1
    WHERE p.object_id=OBJECT_ID(N'Aislamiento.Entidad_Contabilidad')
      AND p.target_object_id=OBJECT_ID(N'Contabilidad.Feriado')
      AND p.operation IS NULL AND p.predicate_type_desc IN ('FILTER','BLOCK')) <> 2
    THROW 58072, N'Contabilidad.Feriado debe tener activos su filtro y su bloqueo por entidad.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    -- 1. Feriados nacionales ----------------------------------------------------------
    IF OBJECT_ID(N'Contabilidad.FeriadoNacional', N'U') IS NULL
    BEGIN
        CREATE TABLE Contabilidad.FeriadoNacional (
            IdFeriadoNacional int IDENTITY(1,1) NOT NULL,
            Nombre varchar(150) NOT NULL,
            FechaDesde date NOT NULL,
            FechaHasta date NOT NULL,
            FechaOriginal date NULL,
            MotivoTraslado varchar(200) NULL,
            RegistradoPor int NOT NULL,
            FechaRegistro datetime2(3) NOT NULL
                CONSTRAINT DF_FeriadoNacional_FechaRegistro DEFAULT (SYSUTCDATETIME()),
            CONSTRAINT PK_FeriadoNacional PRIMARY KEY (IdFeriadoNacional),
            CONSTRAINT UQ_FeriadoNacional_Nombre_Desde UNIQUE (Nombre, FechaDesde),
            CONSTRAINT CK_FeriadoNacional_Rango CHECK (FechaHasta >= FechaDesde),
            CONSTRAINT CK_FeriadoNacional_Traslado CHECK (
                (FechaOriginal IS NULL AND MotivoTraslado IS NULL)
                OR (FechaOriginal IS NOT NULL AND MotivoTraslado IS NOT NULL))
        );
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común', @level0type=N'SCHEMA',
            @level0name=N'Contabilidad', @level1type=N'TABLE', @level1name=N'FeriadoNacional';
    END;

    IF COL_LENGTH(N'Contabilidad.Feriado', N'IdFeriadoNacional') IS NULL
    BEGIN
        -- Sin filtro ni bloqueo se ven y se enlazan los feriados de todas las entidades. La
        -- tabla queda bloqueada y los dos vuelven antes de confirmar
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
            DROP FILTER PREDICATE ON Contabilidad.Feriado,
            DROP BLOCK PREDICATE ON Contabilidad.Feriado;');
        ALTER TABLE Contabilidad.Feriado ADD IdFeriadoNacional int NULL;

        -- El mismo feriado con otras fechas en otra entidad lo resuelve una persona
        IF EXISTS (
            SELECT 1 FROM Contabilidad.Feriado AS a
            JOIN Contabilidad.Feriado AS b
                ON b.IdEntidad > a.IdEntidad
                AND b.FechaDesde <= a.FechaHasta AND b.FechaHasta >= a.FechaDesde
            WHERE a.FestivaNacional=1 AND b.FestivaNacional=1
              AND EXISTS (
                SELECT a.Nombre, a.FechaDesde, a.FechaHasta, a.FechaOriginal, a.MotivoTraslado
                EXCEPT
                SELECT b.Nombre, b.FechaDesde, b.FechaHasta, b.FechaOriginal, b.MotivoTraslado))
            THROW 58073, N'Dos entidades tienen un feriado nacional que se cruza con datos distintos; iguálelos antes.', 1;

        INSERT Contabilidad.FeriadoNacional
            (Nombre, FechaDesde, FechaHasta, FechaOriginal, MotivoTraslado, RegistradoPor)
        SELECT f.Nombre, f.FechaDesde, f.FechaHasta, f.FechaOriginal, f.MotivoTraslado, f.RegistradoPor
        FROM Contabilidad.Feriado AS f
        WHERE f.FestivaNacional=1 AND NOT EXISTS (
            SELECT 1 FROM Contabilidad.Feriado AS previo
            WHERE previo.FestivaNacional=1 AND previo.IdEntidad < f.IdEntidad
              AND previo.Nombre=f.Nombre AND previo.FechaDesde=f.FechaDesde)
        ORDER BY f.FechaDesde, f.Nombre;

        EXEC(N'UPDATE f SET IdFeriadoNacional=n.IdFeriadoNacional
              FROM Contabilidad.Feriado AS f
              JOIN Contabilidad.FeriadoNacional AS n
                ON n.Nombre=f.Nombre AND n.FechaDesde=f.FechaDesde
              WHERE f.FestivaNacional=1;');
        EXEC(N'ALTER TABLE Contabilidad.Feriado WITH CHECK ADD
                CONSTRAINT FK_Feriado_FeriadoNacional FOREIGN KEY (IdFeriadoNacional)
                    REFERENCES Contabilidad.FeriadoNacional (IdFeriadoNacional),
                CONSTRAINT CK_Feriado_Nacional CHECK (
                    (FestivaNacional=1 AND IdFeriadoNacional IS NOT NULL)
                    OR (FestivaNacional=0 AND IdFeriadoNacional IS NULL));');
        -- Una sola copia de cada feriado nacional por entidad
        EXEC(N'CREATE UNIQUE INDEX UX_Feriado_FeriadoNacional
                ON Contabilidad.Feriado (IdEntidad, IdFeriadoNacional)
                WHERE IdFeriadoNacional IS NOT NULL;');

        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Contabilidad.Feriado,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Contabilidad.Feriado;');
    END;

    -- 2. Índices oficiales ------------------------------------------------------------
    IF OBJECT_ID(N'Parametros.SerieOficial', N'U') IS NULL
    BEGIN
        CREATE TABLE Parametros.SerieOficial (
            IdSerie int IDENTITY(1,1) NOT NULL,
            Codigo varchar(30) COLLATE Latin1_General_100_BIN2 NOT NULL,
            Nombre nvarchar(120) NOT NULL,
            Unidad varchar(12) COLLATE Latin1_General_100_BIN2 NOT NULL,
            Periodicidad varchar(12) COLLATE Latin1_General_100_BIN2 NOT NULL,
            Fuente nvarchar(200) NOT NULL,
            CreadoPor varchar(64) COLLATE Latin1_General_100_BIN2 NULL,
            FechaCreacion datetime2(3) NOT NULL
                CONSTRAINT DF_SerieOficial_FechaCreacion DEFAULT (SYSUTCDATETIME()),
            CONSTRAINT PK_SerieOficial PRIMARY KEY (IdSerie),
            CONSTRAINT UQ_SerieOficial_Codigo UNIQUE (Codigo),
            CONSTRAINT CK_SerieOficial_Codigo CHECK (LEN(Codigo)>0 AND Codigo NOT LIKE '%[^A-Z0-9_]%'),
            CONSTRAINT CK_SerieOficial_Nombre CHECK (LEN(TRIM(Nombre))>0),
            CONSTRAINT CK_SerieOficial_Fuente CHECK (LEN(TRIM(Fuente))>0),
            CONSTRAINT CK_SerieOficial_Unidad CHECK (Unidad IN ('PORCENTAJE','INDICE')),
            CONSTRAINT CK_SerieOficial_Periodicidad
                CHECK (Periodicidad IN ('DIARIA','SEMANAL','MENSUAL','TRIMESTRAL','SEMESTRAL','ANUAL'))
        );
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común', @level0type=N'SCHEMA',
            @level0name=N'Parametros', @level1type=N'TABLE', @level1name=N'SerieOficial';
    END;
    IF OBJECT_ID(N'Parametros.SerieOficialValor', N'U') IS NULL
    BEGIN
        -- Como en las series propias, corregir un valor agrega otra revisión de la fecha
        CREATE TABLE Parametros.SerieOficialValor (
            IdSerie int NOT NULL,
            Fecha date NOT NULL,
            Revision smallint NOT NULL CONSTRAINT DF_SerieOficialValor_Revision DEFAULT (1),
            Valor decimal(18,8) NOT NULL,
            CreadoPor varchar(64) COLLATE Latin1_General_100_BIN2 NULL,
            FechaCreacion datetime2(3) NOT NULL
                CONSTRAINT DF_SerieOficialValor_FechaCreacion DEFAULT (SYSUTCDATETIME()),
            CONSTRAINT PK_SerieOficialValor PRIMARY KEY (IdSerie, Fecha, Revision),
            CONSTRAINT CK_SerieOficialValor_Revision CHECK (Revision > 0),
            CONSTRAINT FK_SerieOficialValor_Serie FOREIGN KEY (IdSerie)
                REFERENCES Parametros.SerieOficial (IdSerie)
        );
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común', @level0type=N'SCHEMA',
            @level0name=N'Parametros', @level1type=N'TABLE', @level1name=N'SerieOficialValor';
    END;

    IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
        EXEC(N'GRANT SELECT, INSERT, UPDATE, DELETE ON OBJECT::Contabilidad.FeriadoNacional TO multientidad_aplicacion;
              GRANT SELECT, INSERT ON OBJECT::Parametros.SerieOficial TO multientidad_aplicacion;
              GRANT SELECT, INSERT ON OBJECT::Parametros.SerieOficialValor TO multientidad_aplicacion;');

    -- 3. Comprobación final -----------------------------------------------------------
    IF (SELECT COUNT(DISTINCT p.predicate_type_desc) FROM sys.security_predicates AS p
        JOIN sys.security_policies AS s ON s.object_id=p.object_id AND s.is_enabled=1
        WHERE p.object_id=OBJECT_ID(N'Aislamiento.Entidad_Contabilidad')
          AND p.target_object_id=OBJECT_ID(N'Contabilidad.Feriado')
          AND p.operation IS NULL AND p.predicate_type_desc IN ('FILTER','BLOCK')) <> 2
        THROW 58074, N'Falta el aislamiento por entidad en Contabilidad.Feriado.', 1;
    IF NOT EXISTS (
            SELECT 1 FROM sys.check_constraints
            WHERE parent_object_id=OBJECT_ID(N'Contabilidad.Feriado') AND name=N'CK_Feriado_Nacional'
              AND is_disabled=0 AND is_not_trusted=0)
        OR NOT EXISTS (
            SELECT 1 FROM sys.foreign_keys
            WHERE parent_object_id=OBJECT_ID(N'Contabilidad.Feriado') AND name=N'FK_Feriado_FeriadoNacional'
              AND is_disabled=0 AND is_not_trusted=0)
        OR NOT EXISTS (
            SELECT 1 FROM sys.indexes
            WHERE object_id=OBJECT_ID(N'Contabilidad.Feriado') AND name=N'UX_Feriado_FeriadoNacional'
              AND is_unique=1 AND is_disabled=0)
        THROW 58074, N'El enlace de los feriados nacionales está incompleto.', 1;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
