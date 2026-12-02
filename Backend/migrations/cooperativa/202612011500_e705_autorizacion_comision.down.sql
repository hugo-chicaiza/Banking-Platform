SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57351, 'Confirme la base destino de E7-05.', 1;
IF EXISTS (
    SELECT 1 FROM sys.parameters
    WHERE object_id=OBJECT_ID(N'Transacciones.usp_AutorizarOperacion')
      AND name=N'@ComisionAplicada'
)
BEGIN
    DECLARE @sql nvarchar(max)=OBJECT_DEFINITION(OBJECT_ID(N'Transacciones.usp_AutorizarOperacion'));
    DECLARE @firma nvarchar(200)=N', @ComisionAplicada decimal(18,2) = NULL';
    DECLARE @calculo nvarchar(400)=N'SELECT @Comision = ISNULL(SUM(MontoComision), 0) FROM Transacciones.fn_CalcularComision(@TipoTransaccion, @IdCanal, @Monto, @Dia);';
    DECLARE @ajuste nvarchar(800)=N'IF @ComisionAplicada IS NULL '+@calculo+
        N' ELSE BEGIN IF @ComisionAplicada < 0 THROW 57351, ''Comision aplicada invalida.'', 1; SET @Comision = @ComisionAplicada; END;';
    IF CHARINDEX(@firma,@sql)=0 OR CHARINDEX(@ajuste,@sql)=0
        THROW 57351, 'La definicion del autorizador requiere conciliacion.', 1;
    SET @sql=REPLACE(REPLACE(@sql,@ajuste,@calculo),@firma,N'');
    DECLARE @proc int=CHARINDEX(N'PROCEDURE',@sql);
    IF @proc=0 THROW 57351, 'No se reconoce la cabecera del autorizador.', 1;
    SET @sql=N'ALTER '+SUBSTRING(@sql,@proc,LEN(@sql));
    EXEC sys.sp_executesql @sql;
END;
