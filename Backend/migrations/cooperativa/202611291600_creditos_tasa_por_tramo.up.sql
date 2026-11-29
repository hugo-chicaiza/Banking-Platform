/* Tasas de crédito por tramos de monto y plazo (2026-11-29). La regulación fija techos por
   segmento y la entidad puede diferenciar sus tasas por monto y por plazo. Antes, dos tasas
   del mismo monto con distinto plazo máximo (24 y 60 meses) hacían fallar la evaluación con
   55103; ahora rige el tramo más corto que cubre el plazo pedido, igual que
   creditos/service.py (_del_tramo).

   Parche de Credito.usp_EvaluarSolicitudCredito: se cambia solo la consulta de la tasa
   (el filtro queda igual) sobre la definición vigente. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57523, 'Falta confirmar la base destino (tasas por tramo de plazo).', 1;

DECLARE @lf nchar(1) = NCHAR(10);
DECLARE @def nvarchar(max) = REPLACE(OBJECT_DEFINITION(OBJECT_ID(N'Credito.usp_EvaluarSolicitudCredito')), NCHAR(13), N'');
DECLARE @inicio nvarchar(400) = N'SELECT @Tasas = COUNT(*), @TasaVigente = MAX(TasaNominalAnual) FROM Credito.TasaInteres';
DECLARE @fin nvarchar(400) = N'AND VigenciaDesde <= @Fecha AND (VigenciaHasta IS NULL OR VigenciaHasta > @Fecha);' + @lf + N'    IF @Tasas > 1 THROW 55103';

IF CHARINDEX(N'WITH aplican AS', @def) > 0
    RETURN;  -- ya aplicada
IF CHARINDEX(@inicio, @def) = 0 OR CHARINDEX(@fin, @def) = 0
    THROW 57523, 'usp_EvaluarSolicitudCredito no tiene la consulta de tasas esperada.', 1;

SET @def = REPLACE(@def, @inicio,
    N'WITH aplican AS (SELECT TasaNominalAnual, PlazoMaximoMeses FROM Credito.TasaInteres');
SET @def = REPLACE(@def, @fin,
    N'AND VigenciaDesde <= @Fecha AND (VigenciaHasta IS NULL OR VigenciaHasta > @Fecha))' + @lf
    + N'    -- Tramos por plazo: rige el tramo más corto que cubre el plazo pedido' + @lf
    + N'    SELECT @Tasas = COUNT(*), @TasaVigente = MAX(TasaNominalAnual) FROM aplican' + @lf
    + N'    WHERE PlazoMaximoMeses = (SELECT MIN(PlazoMaximoMeses) FROM aplican);' + @lf
    + N'    IF @Tasas > 1 THROW 55103');
SET @def = STUFF(@def, PATINDEX(N'%CREATE%PROC%', @def), CHARINDEX(N'PROC', @def, PATINDEX(N'%CREATE%PROC%', @def)) - PATINDEX(N'%CREATE%PROC%', @def), N'CREATE OR ALTER ');
EXEC sys.sp_executesql @def;
