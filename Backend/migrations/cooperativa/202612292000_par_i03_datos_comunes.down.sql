-- Reversión de los datos comunes de PAR-I03. Se ejecuta a mano y solo fuera de producción.
-- Cada cooperativa conserva su copia de los feriados nacionales; si una serie oficial o un
-- feriado sin copia se fuera a perder, se niega.
SET NOCOUNT ON;
SET XACT_ABORT ON;

IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58071, N'Confirme la base destino de los datos comunes de PAR-I03.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    -- 1. Índices oficiales
    IF OBJECT_ID(N'Parametros.SerieOficial', N'U') IS NOT NULL
    BEGIN
        IF EXISTS (SELECT 1 FROM Parametros.SerieOficial WITH (TABLOCKX, HOLDLOCK))
            THROW 58075, N'Hay series oficiales; la reversión eliminaría datos.', 1;
        DROP TABLE Parametros.SerieOficialValor, Parametros.SerieOficial;
    END;

    -- 2. Feriados nacionales. Sin el filtro se ven las copias de todas las entidades
    IF COL_LENGTH(N'Contabilidad.Feriado', N'IdFeriadoNacional') IS NOT NULL
    BEGIN
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
            DROP FILTER PREDICATE ON Contabilidad.Feriado;');
        EXEC(N'IF EXISTS (
                SELECT 1 FROM Contabilidad.FeriadoNacional AS n WITH (TABLOCKX, HOLDLOCK)
                WHERE NOT EXISTS (SELECT 1 FROM Contabilidad.Feriado AS f
                                  WHERE f.IdFeriadoNacional=n.IdFeriadoNacional))
            THROW 58075, N''Hay feriados nacionales que ninguna entidad tiene; la reversión los eliminaría.'', 1;');
        DROP INDEX UX_Feriado_FeriadoNacional ON Contabilidad.Feriado;
        ALTER TABLE Contabilidad.Feriado
            DROP CONSTRAINT CK_Feriado_Nacional, CONSTRAINT FK_Feriado_FeriadoNacional;
        ALTER TABLE Contabilidad.Feriado DROP COLUMN IdFeriadoNacional;
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Contabilidad.Feriado;');
    END;
    IF OBJECT_ID(N'Contabilidad.FeriadoNacional', N'U') IS NOT NULL
        DROP TABLE Contabilidad.FeriadoNacional;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
