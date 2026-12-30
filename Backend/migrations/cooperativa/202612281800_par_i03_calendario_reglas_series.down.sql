-- Reversión de PAR-I03.1. Se ejecuta a mano y solo fuera de producción. No elimina datos:
-- si hay reglas, series o feriados que la estructura anterior no admite, se niega.
SET NOCOUNT ON;
SET XACT_ABORT ON;

IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57971, N'Confirme la base destino de PAR-I03.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    -- 1. Reglas y series. Sin el filtro se ven las filas de todas las entidades
    IF OBJECT_ID(N'ProductosFinancieros.SubProductoCalendario', N'U') IS NOT NULL
    BEGIN
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_ProductosFinancieros
            DROP FILTER PREDICATE ON ProductosFinancieros.SubProductoCalendario,
            DROP BLOCK PREDICATE ON ProductosFinancieros.SubProductoCalendario;');
        IF EXISTS (SELECT 1 FROM ProductosFinancieros.SubProductoCalendario)
            THROW 57977, N'Hay reglas de calendario; la reversión eliminaría datos.', 1;
        DROP TABLE ProductosFinancieros.SubProductoCalendario;
    END;
    IF OBJECT_ID(N'Parametros.SerieIndiceValor', N'U') IS NOT NULL
    BEGIN
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Parametros
            DROP FILTER PREDICATE ON Parametros.SerieIndiceValor,
            DROP BLOCK PREDICATE ON Parametros.SerieIndiceValor;');
        IF EXISTS (SELECT 1 FROM Parametros.SerieIndiceValor)
            THROW 57977, N'Hay valores de índices; la reversión eliminaría datos.', 1;
        DROP TABLE Parametros.SerieIndiceValor;
    END;
    IF OBJECT_ID(N'Parametros.SerieIndice', N'U') IS NOT NULL
    BEGIN
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Parametros
            DROP FILTER PREDICATE ON Parametros.SerieIndice,
            DROP BLOCK PREDICATE ON Parametros.SerieIndice;');
        IF EXISTS (SELECT 1 FROM Parametros.SerieIndice)
            THROW 57977, N'Hay series de índices; la reversión eliminaría datos.', 1;
        DROP TABLE Parametros.SerieIndice;
    END;

    -- 2. Feriados: vuelven la unicidad y el ámbito que había
    DECLARE @feriado int = OBJECT_ID(N'Contabilidad.Feriado');
    DECLARE @anterior nvarchar(3750) = (
        SELECT CONVERT(nvarchar(3750), p.value) FROM sys.extended_properties AS p
        JOIN sys.check_constraints AS k ON k.object_id=p.major_id
        WHERE p.class=1 AND p.name=N'par_i03_anterior'
          AND k.parent_object_id=@feriado AND k.name=N'CK_Feriado_Ambito');
    -- La propiedad cuelga de la restricción (clase 1) o del índice (clase 7)
    DECLARE @restriccion bit = (
        SELECT i.is_unique_constraint FROM sys.indexes AS i
        LEFT JOIN sys.key_constraints AS k
            ON k.parent_object_id=i.object_id AND k.unique_index_id=i.index_id
        WHERE i.object_id=@feriado AND i.name=N'UQ_Feriado_Nombre_Desde'
          AND EXISTS (SELECT 1 FROM sys.extended_properties AS p
                      WHERE p.name=N'par_i03_ampliada'
                        AND ((p.class=1 AND p.major_id=k.object_id)
                          OR (p.class=7 AND p.major_id=i.object_id AND p.minor_id=i.index_id))));

    IF @anterior IS NOT NULL OR @restriccion IS NOT NULL
    BEGIN
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
            DROP FILTER PREDICATE ON Contabilidad.Feriado;');
        IF @restriccion IS NOT NULL
        BEGIN
            IF EXISTS (SELECT 1 FROM Contabilidad.Feriado
                       GROUP BY IdEntidad, Nombre, FechaDesde HAVING COUNT(*)>1)
                THROW 57977, N'Un feriado rige en varias ciudades; la unicidad anterior no lo admite.', 1;
            IF @restriccion=1
            BEGIN
                ALTER TABLE Contabilidad.Feriado DROP CONSTRAINT UQ_Feriado_Nombre_Desde;
                ALTER TABLE Contabilidad.Feriado ADD CONSTRAINT UQ_Feriado_Nombre_Desde
                    UNIQUE (IdEntidad, Nombre, FechaDesde);
            END
            ELSE
            BEGIN
                DROP INDEX UQ_Feriado_Nombre_Desde ON Contabilidad.Feriado;
                CREATE UNIQUE INDEX UQ_Feriado_Nombre_Desde
                    ON Contabilidad.Feriado (IdEntidad, Nombre, FechaDesde);
            END;
        END;
        IF @anterior IS NOT NULL
        BEGIN
            -- Si un feriado local no cabe en la definición anterior, falla y se deshace todo
            ALTER TABLE Contabilidad.Feriado DROP CONSTRAINT CK_Feriado_Ambito;
            DECLARE @volver nvarchar(max) = N'ALTER TABLE Contabilidad.Feriado WITH CHECK
                ADD CONSTRAINT CK_Feriado_Ambito CHECK ' + @anterior + N';';
            EXEC sys.sp_executesql @volver;
        END;
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Contabilidad.Feriado;');
    END;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
