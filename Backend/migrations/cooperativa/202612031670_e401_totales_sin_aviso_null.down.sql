/* E4-01: conserva la definición desplegada salvo los dos términos de la suma. */
SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @sql nvarchar(max) = OBJECT_DEFINITION(OBJECT_ID(N'Contabilidad.usp_ContabilizarAsiento', N'P'));
DECLARE @debito nvarchar(100) = N'CASE WHEN TipoMovimiento = ''DEBITO'' THEN Monto ELSE 0 END';
DECLARE @credito nvarchar(100) = N'CASE WHEN TipoMovimiento = ''CREDITO'' THEN Monto ELSE 0 END';
DECLARE @nuevoDebito nvarchar(100) = N'CASE WHEN TipoMovimiento = ''DEBITO'' THEN Monto END';
DECLARE @nuevoCredito nvarchar(100) = N'CASE WHEN TipoMovimiento = ''CREDITO'' THEN Monto END';
DECLARE @cabecera int = CHARINDEX(N'PROCEDURE', UPPER(@sql));

IF @sql IS NULL OR @cabecera IS NULL OR @cabecera = 0
   OR UPPER(LTRIM(RTRIM(LEFT(@sql, NULLIF(@cabecera, 0) - 1)))) NOT IN (N'CREATE', N'ALTER', N'CREATE OR ALTER')
    THROW 57905, N'No se reconoce la definición de usp_ContabilizarAsiento.', 1;

IF CHARINDEX(@nuevoDebito, @sql) > 0 AND CHARINDEX(@nuevoCredito, @sql) > 0
    RETURN;

IF CHARINDEX(@debito, @sql) = 0 OR CHARINDEX(@credito, @sql) = 0
    THROW 57905, N'No se reconocen las agregaciones de usp_ContabilizarAsiento.', 1;

SET @sql = N'ALTER ' + SUBSTRING(@sql, @cabecera, LEN(@sql));
SET @sql = REPLACE(REPLACE(@sql, @debito, @nuevoDebito), @credito, @nuevoCredito);
EXEC sys.sp_executesql @sql;
