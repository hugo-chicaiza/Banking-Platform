SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57532, 'Falta confirmar la base destino de la evaluación de crédito.', 1;

DECLARE @def nvarchar(max) = REPLACE(OBJECT_DEFINITION(OBJECT_ID(N'Credito.usp_EvaluarSolicitudCredito')), NCHAR(13), N'');
DECLARE @PoliticaAnterior nvarchar(max) = N'SELECT Clave, Valor FROM (SELECT p.Clave, p.Valor, ROW_NUMBER() OVER (PARTITION BY p.Clave ORDER BY p.VigenciaDesde DESC) AS rn
                              FROM Credito.ParametroPolitica p
                              WHERE p.Estado = ''Activo'' AND p.VigenciaDesde <= @Fecha AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta > @Fecha)) x
    WHERE rn = 1;';
DECLARE @PoliticaNueva nvarchar(max) = N'SELECT Clave, Valor FROM Credito.fn_PoliticaVigente(@Fecha) WHERE Valor IS NOT NULL;';

DECLARE @TasaAnterior nvarchar(max) = N'WITH aplican AS (SELECT TasaNominalAnual, PlazoMaximoMeses FROM Credito.TasaInteres
    WHERE IdTipoCredito';
DECLARE @TasaNueva nvarchar(max) = N'WITH aplican AS (
    SELECT TasaNominalAnual, PlazoMaximoMeses
    FROM Credito.fn_TasasConfiguradas(@IdSubProducto,@Fecha)
    WHERE @Plazo BETWEEN PlazoMinimoMeses AND PlazoMaximoMeses
      AND @Monto>=MontoMinimo AND (MontoMaximo IS NULL OR @Monto<=MontoMaximo)
    UNION ALL
    SELECT TasaNominalAnual, PlazoMaximoMeses FROM Credito.TasaInteres
    WHERE NOT EXISTS (SELECT 1 FROM Credito.fn_ConfiguracionVigente(''tasas'',@IdSubProducto,@Fecha))
      AND IdTipoCredito';

DECLARE @TopeAnterior nvarchar(max) = N'ELSE IF EXISTS (SELECT 1 FROM @P WHERE Clave = ''TASA_MAXIMA_'' + @CodigoTipo AND @Tasa * 100 > Valor)';
DECLARE @TopeNueva nvarchar(max) = N'ELSE IF EXISTS (
        SELECT 1 FROM Credito.fn_ConfiguracionVigente(''condiciones'',@IdSubProducto,@Fecha) c
        WHERE @Plazo NOT BETWEEN TRY_CONVERT(smallint,JSON_VALUE(c.Filas,''$[0].plazoMinimoMeses''))
                             AND TRY_CONVERT(smallint,JSON_VALUE(c.Filas,''$[0].plazoMaximoMeses''))
           OR NOT EXISTS (
                SELECT 1 FROM OPENJSON(c.Filas,''$[0].sistemasAmortizacion'') a
                JOIN Credito.CreditoSolicitud s ON s.IdSolicitud=@IdSolicitud
                    AND s.SistemaAmortizacion=CONVERT(varchar(10),a.value)
           )
    ) SELECT @Resultado = ''RECHAZADA'', @Motivo = N''El plazo o sistema no aplica al modelo comercial.'';
    ELSE IF @Tasa * 100 > COALESCE(
        (SELECT p.Valor FROM @P p JOIN Credito.TipoCredito t ON t.IdTipoCredito=@IdTipo
         WHERE p.Clave=''TASA_MAXIMA_''+t.Subsegmento),
        (SELECT Valor FROM @P WHERE Clave=''TASA_MAXIMA_''+@CodigoTipo)
    )';

DECLARE @FechaAnterior nvarchar(max) = N'@Fecha = s.FechaSolicitud';
DECLARE @FechaNueva nvarchar(max) = N'@Fecha = COALESCE(
        (SELECT f.Fecha FROM Contabilidad.FechaContable f WHERE f.IdFechaContable=s.IdFechaContable),
        s.FechaSolicitud)';

IF CHARINDEX(@PoliticaNueva,@def)>0 AND CHARINDEX(@TasaNueva,@def)>0
   AND CHARINDEX(@TopeNueva,@def)>0 AND CHARINDEX(@FechaNueva,@def)>0
    RETURN;
IF @def IS NULL OR CHARINDEX(@PoliticaAnterior,@def)=0
   OR CHARINDEX(@TasaAnterior,@def)=0 OR CHARINDEX(@TopeAnterior,@def)=0 OR CHARINDEX(@FechaAnterior,@def)=0
    THROW 57532, 'El evaluador debe tener la versión esperada antes de migrar E9-01.', 1;

SET @def=REPLACE(REPLACE(REPLACE(REPLACE(@def,@PoliticaAnterior,@PoliticaNueva),@TasaAnterior,@TasaNueva),
    @TopeAnterior,@TopeNueva),@FechaAnterior,@FechaNueva);
-- OBJECT_DEFINITION conserva el encabezado con el que se creó el procedimiento.
DECLARE @inicio int=PATINDEX(N'%CREATE%PROC%',@def);
IF @inicio>0
    SET @def=STUFF(@def,@inicio,CHARINDEX(N'PROC',@def,@inicio)-@inicio,N'CREATE OR ALTER ');
EXEC sys.sp_executesql @def;
