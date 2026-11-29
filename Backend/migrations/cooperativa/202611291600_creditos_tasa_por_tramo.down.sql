/* Revierte 202611291600: la evaluación vuelve a exigir una sola tasa por monto y plazo. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57523, 'Falta confirmar la base destino (tasas por tramo de plazo).', 1;

DECLARE @lf nchar(1) = NCHAR(10);
DECLARE @def nvarchar(max) = REPLACE(OBJECT_DEFINITION(OBJECT_ID(N'Credito.usp_EvaluarSolicitudCredito')), NCHAR(13), N'');
DECLARE @desde int = CHARINDEX(N'(VigenciaHasta IS NULL OR VigenciaHasta > @Fecha))' + @lf, @def);
DECLARE @hasta int = CHARINDEX(N'IF @Tasas > 1 THROW 55103', @def, @desde);
IF CHARINDEX(N'WITH aplican AS', @def) = 0
    RETURN;  -- no estaba aplicada
IF @desde = 0 OR @hasta = 0
    THROW 57523, 'usp_EvaluarSolicitudCredito no tiene el parche esperado.', 1;

-- Quita el cierre del CTE y la selección por tramo; restaura la consulta directa
SET @def = STUFF(@def, @desde, @hasta - @desde,
    N'(VigenciaHasta IS NULL OR VigenciaHasta > @Fecha);' + @lf + N'    ');
SET @def = REPLACE(@def, N'WITH aplican AS (SELECT TasaNominalAnual, PlazoMaximoMeses FROM Credito.TasaInteres',
    N'SELECT @Tasas = COUNT(*), @TasaVigente = MAX(TasaNominalAnual) FROM Credito.TasaInteres');
SET @def = STUFF(@def, PATINDEX(N'%CREATE%PROC%', @def), CHARINDEX(N'PROC', @def, PATINDEX(N'%CREATE%PROC%', @def)) - PATINDEX(N'%CREATE%PROC%', @def), N'CREATE OR ALTER ');
EXEC sys.sp_executesql @def;
