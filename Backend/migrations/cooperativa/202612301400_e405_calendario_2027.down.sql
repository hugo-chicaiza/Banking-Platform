/* Reversión del calendario contable de 2027, en la entidad de la sesión. Se ejecuta a mano.
   Se niega si algún día de 2027 ya está en curso o tiene movimientos.
   Conserva los feriados que registró una persona. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58446, N'Confirme la base destino del calendario de 2027.', 1;
DECLARE @entidad smallint = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'));
IF @entidad IS NULL
    THROW 58446, N'Falta la entidad de la migracion.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    DECLARE @recurso nvarchar(255) = CONCAT(N'Contabilidad.ContabilizarAsiento',
        CASE WHEN @entidad <> 1 THEN CONCAT(N':', @entidad) END), @bloqueo int;
    EXEC @bloqueo = sys.sp_getapplock @Resource = @recurso, @LockMode = 'Exclusive',
        @LockOwner = 'Transaction', @LockTimeout = 10000;
    IF @bloqueo < 0
        THROW 58446, N'No se pudo obtener el bloqueo de contabilización.', 1;

    -- Si el 1 de enero aún no está en curso, tampoco los días siguientes
    IF EXISTS (SELECT 1 FROM Contabilidad.fn_FechaModificable('20270101')
               WHERE Modificable = 0 AND Motivo <> 'FECHA_NO_ENCONTRADA')
        THROW 58449, N'El calendario de 2027 ya se usó; no se puede quitar.', 1;

    -- Ni los usa ninguna tabla que guarde el día contable
    DECLARE @usos nvarchar(max) = (
        SELECT STRING_AGG(CONVERT(nvarchar(max), CONCAT(
                   N' OR EXISTS (SELECT 1 FROM ', QUOTENAME(s.name), N'.', QUOTENAME(t.name),
                   N' AS r JOIN Contabilidad.FechaContable AS d',
                   N' ON d.IdFechaContable = r.IdFechaContable',
                   N' WHERE d.IdEntidad = @entidad AND d.Anio = 2027)')), N'')
        FROM sys.columns AS c
        JOIN sys.tables AS t ON t.object_id = c.object_id
        JOIN sys.schemas AS s ON s.schema_id = t.schema_id
        WHERE c.name = N'IdFechaContable'
          AND t.object_id <> OBJECT_ID(N'Contabilidad.FechaContable'));
    DECLARE @usado bit = 0,
            @consulta nvarchar(max) = CONCAT(N'IF 1 = 0', @usos, N' SET @usado = 1;');
    EXEC sys.sp_executesql @consulta, N'@entidad smallint, @usado bit OUTPUT', @entidad, @usado OUTPUT;
    IF @usado = 1
        THROW 58449, N'El calendario de 2027 ya se usó; no se puede quitar.', 1;

    DELETE Contabilidad.FechaContable WHERE IdEntidad = @entidad AND Anio = 2027;
    DELETE Contabilidad.PeriodoContable WHERE IdEntidad = @entidad AND Anio = 2027;
    DELETE f FROM Contabilidad.Feriado AS f
    JOIN Contabilidad.FeriadoNacional AS n ON n.IdFeriadoNacional = f.IdFeriadoNacional
    WHERE f.IdEntidad = @entidad AND n.RegistradoPor = 0
      AND n.FechaDesde BETWEEN '20270101' AND '20271231';

    -- Los nacionales se quitan con la última copia. Sin el filtro se ven las de todas las entidades
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
        DROP FILTER PREDICATE ON Contabilidad.Feriado;');
    EXEC(N'DELETE n FROM Contabilidad.FeriadoNacional AS n
        WHERE n.RegistradoPor = 0 AND n.FechaDesde BETWEEN ''20270101'' AND ''20271231''
          AND NOT EXISTS (SELECT 1 FROM Contabilidad.Feriado AS f
                          WHERE f.IdFeriadoNacional = n.IdFeriadoNacional);');
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Contabilidad.Feriado;');

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
