SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57351, 'Confirme la base destino de E7-05.', 1;

DECLARE @sql nvarchar(max) = OBJECT_DEFINITION(OBJECT_ID(N'Transacciones.usp_AutorizarOperacion', N'P'));
IF @sql IS NULL THROW 57351, 'Falta el autorizador institucional.', 1;
IF NOT EXISTS (
    SELECT 1 FROM sys.parameters
    WHERE object_id=OBJECT_ID(N'Transacciones.usp_AutorizarOperacion')
      AND name=N'@ComisionAplicada'
)
BEGIN
    DECLARE @firma nvarchar(200)=N'@Comision decimal(18,2) = NULL OUTPUT';
    DECLARE @calculo nvarchar(400)=N'SELECT @Comision = ISNULL(SUM(MontoComision), 0) FROM Transacciones.fn_CalcularComision(@TipoTransaccion, @IdCanal, @Monto, @Dia);';
    IF CHARINDEX(@firma,@sql)=0 OR CHARINDEX(@calculo,@sql)=0
        THROW 57351, 'La definicion del autorizador requiere conciliacion.', 1;
    SET @sql=REPLACE(@sql,@firma,@firma+N', @ComisionAplicada decimal(18,2) = NULL');
    SET @sql=REPLACE(@sql,@calculo,N'IF @ComisionAplicada IS NULL '+@calculo+
        N' ELSE BEGIN IF @ComisionAplicada < 0 THROW 57351, ''Comision aplicada invalida.'', 1; SET @Comision = @ComisionAplicada; END;');
    DECLARE @proc int=CHARINDEX(N'PROCEDURE',@sql);
    IF @proc=0 THROW 57351, 'No se reconoce la cabecera del autorizador.', 1;
    SET @sql=N'ALTER '+SUBSTRING(@sql,@proc,LEN(@sql));
    EXEC sys.sp_executesql @sql;
END;
