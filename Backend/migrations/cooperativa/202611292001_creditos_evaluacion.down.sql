-- Revierte los cuatro cambios de E9-01 y conserva el parche de tasas por tramo.
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57532, 'Falta confirmar la base destino del reverso de evaluación.', 1;

DECLARE @salto nchar(1) = NCHAR(10);
DECLARE @def nvarchar(max) = REPLACE(OBJECT_DEFINITION(OBJECT_ID(N'Credito.usp_EvaluarSolicitudCredito')), NCHAR(13), N'');
IF @def IS NULL
    THROW 57532, 'No se pudo leer el evaluador de crédito.', 1;

DECLARE @fechaAnterior nvarchar(90) = N'@Fecha = s.FechaSolicitud';
DECLARE @politicaAnterior nvarchar(max) = N'SELECT Clave, Valor FROM (SELECT p.Clave, p.Valor, ROW_NUMBER() OVER (PARTITION BY p.Clave ORDER BY p.VigenciaDesde DESC) AS rn
                              FROM Credito.ParametroPolitica p
                              WHERE p.Estado = ''Activo'' AND p.VigenciaDesde <= @Fecha AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta > @Fecha)) x
    WHERE rn = 1;';
DECLARE @tasaAnterior nvarchar(240) = N'WITH aplican AS (SELECT TasaNominalAnual, PlazoMaximoMeses FROM Credito.TasaInteres'
    + @salto + N'    WHERE IdTipoCredito';
DECLARE @topeAnterior nvarchar(200) = N'ELSE IF EXISTS (SELECT 1 FROM @P WHERE Clave = ''TASA_MAXIMA_'' + @CodigoTipo AND @Tasa * 100 > Valor)';

DECLARE @fecha int = CHARINDEX(N'@Fecha = COALESCE(', @def);
DECLARE @politica int = CHARINDEX(N'SELECT Clave, Valor FROM Credito.fn_PoliticaVigente(', @def);
DECLARE @tasa int = CHARINDEX(N'WITH aplican AS (' + @salto, @def);
DECLARE @tope int = CHARINDEX(N'ELSE IF EXISTS (' + @salto
    + N'        SELECT 1 FROM Credito.fn_ConfiguracionVigente(''condiciones''', @def);

IF @fecha = 0 AND @politica = 0 AND @tasa = 0 AND @tope = 0
   AND CHARINDEX(@fechaAnterior, @def) > 0 AND CHARINDEX(@politicaAnterior, @def) > 0
   AND CHARINDEX(@tasaAnterior, @def) > 0 AND CHARINDEX(@topeAnterior, @def) > 0
    RETURN;

-- Cada fin es la primera posición del procedimiento que se conserva.
DECLARE @finFecha int = CHARINDEX(N's.FechaSolicitud),', @def, @fecha) + LEN(N's.FechaSolicitud)');
DECLARE @finPolitica int = CHARINDEX(N';', @def, @politica) + 1;
DECLARE @finTasa int = CHARINDEX(N'IdTipoCredito = @IdTipo AND TipoTasa', @def, @tasa) + LEN(N'IdTipoCredito');
DECLARE @finTope int = CHARINDEX(@salto
    + N'        SELECT @Resultado = ''RECHAZADA'', @Motivo = N''La tasa supera la tasa máxima parametrizada para el tipo de crédito.'';',
    @def, @tope);
IF NOT (@fecha > 0 AND @fecha < @finFecha AND @finFecha <= @politica
        AND @politica < @finPolitica AND @finPolitica <= @tasa
        AND @tasa < @finTasa AND @finTasa <= @tope AND @tope < @finTope)
    THROW 57532, 'El evaluador no tiene los cuatro cambios de E9-01 en el orden esperado.', 1;

-- SHA-256 de las cuatro cláusulas de la ida, en orden de aparición, con LF entre ellas.
-- Evita borrar cambios posteriores dentro de las cláusulas que se van a restaurar.
DECLARE @fragmentos nvarchar(max) = CONCAT(
    SUBSTRING(@def, @fecha, @finFecha - @fecha), @salto,
    SUBSTRING(@def, @politica, @finPolitica - @politica), @salto,
    SUBSTRING(@def, @tasa, @finTasa - @tasa), @salto,
    SUBSTRING(@def, @tope, @finTope - @tope)
);
IF HASHBYTES('SHA2_256', @fragmentos) <> 0xDB7BE39C22A5BFCEA2807734C5E233E5A0A70A0FAAF925733A66CBE78BD9024D
    THROW 57532, 'Las cláusulas de E9-01 cambiaron después de aplicarse. Revisa el reverso manualmente.', 1;

-- Restaurar de atrás hacia adelante conserva las posiciones anteriores.
SET @def = STUFF(@def, @tope, @finTope - @tope, @topeAnterior);
SET @def = STUFF(@def, @tasa, @finTasa - @tasa, @tasaAnterior);
SET @def = STUFF(@def, @politica, @finPolitica - @politica, @politicaAnterior);
SET @def = STUFF(@def, @fecha, @finFecha - @fecha, @fechaAnterior);

DECLARE @encabezado int = PATINDEX(N'%CREATE%PROC%', @def);
IF @encabezado > 0
    SET @def = STUFF(@def, @encabezado, CHARINDEX(N'PROC', @def, @encabezado) - @encabezado, N'CREATE OR ALTER ');
EXEC sys.sp_executesql @def;
