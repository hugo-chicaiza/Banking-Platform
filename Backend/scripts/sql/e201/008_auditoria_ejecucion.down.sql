/* Quita solo la instrumentación de 008. Conserva el ACL y toda la evidencia. */
SET XACT_ABORT ON;
IF OBJECT_ID('E201.ConsumoE008','U') IS NOT NULL
    THROW 56423,N'El corte ya usa la cola E0-08.',1;
IF DB_NAME() <> N'CooperativaDB' AND DB_NAME() NOT LIKE N'CooperativaDB_E201_Lab[_]%'
    THROW 56421,N'Base fuera del alcance E201.',1;
IF @@TRANCOUNT <> 0 THROW 56421,N'Ejecute sin transacción externa.',1;

DECLARE @sql nvarchar(max) = REPLACE(OBJECT_DEFINITION(OBJECT_ID(N'E201.usp_EjecutarCorte',N'P')),CHAR(13),N'');
IF @sql IS NULL THROW 56421,N'Falta la definición del ejecutor E201.',1;
DECLARE @firma nvarchar(200) = N'PROCEDURE E201.usp_EjecutarCorte @IdSolicitud bigint,@Correlacion nvarchar(max)=NULL OUTPUT';
DECLARE @posFirma int = CHARINDEX(@firma,@sql);
DECLARE @marcaInicio nvarchar(40) = CHAR(10)+N' /* E201-008 BEGIN */';
DECLARE @marcaFin nvarchar(40) = N' /* E201-008 END */';
DECLARE @inicio int = CHARINDEX(@marcaInicio,@sql), @fin int = CHARINDEX(@marcaFin,@sql);
IF @inicio = 0 AND @fin = 0 AND @posFirma = 0 RETURN;
IF @inicio = 0 OR @fin <= @inicio OR @posFirma = 0
    THROW 56421,N'Definición instrumentada distinta de la revisada.',1;
SET @sql = STUFF(@sql,@inicio,@fin+LEN(@marcaFin)-@inicio,N'');
SET @sql = REPLACE(@sql,@firma,N'PROCEDURE E201.usp_EjecutarCorte @IdSolicitud bigint');
SET @sql = N'ALTER ' + SUBSTRING(@sql,@posFirma,LEN(@sql));
EXEC sys.sp_executesql @sql;
