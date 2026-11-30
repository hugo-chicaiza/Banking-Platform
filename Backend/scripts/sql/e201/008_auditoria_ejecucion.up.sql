/* Instalar después de 007. ALTER conserva el ACL del ejecutor institucional. */
SET XACT_ABORT ON;
IF DB_NAME() <> N'CooperativaDB' AND DB_NAME() NOT LIKE N'CooperativaDB_E201_Lab[_]%'
    THROW 56421,N'Base fuera del alcance E201.',1;
IF @@TRANCOUNT <> 0 OR OBJECT_ID(N'E201.usp_PlanWorkOSAuditado',N'P') IS NULL
 OR OBJECT_ID(N'Auditoria.EventoPendiente',N'U') IS NULL
 OR OBJECT_ID(N'Auditoria.trg_EP_E008_Contenido',N'TR') IS NULL
    THROW 56421,N'Instale 007 y la bandeja protegida, sin transacción externa.',1;

DECLARE @sql nvarchar(max) = REPLACE(OBJECT_DEFINITION(OBJECT_ID(N'E201.usp_EjecutarCorte',N'P')),CHAR(13),N'');
IF @sql IS NULL THROW 56421,N'Falta la definición del ejecutor E201.',1;
IF CHARINDEX(N'/* E201-008 BEGIN */',@sql) > 0 RETURN;
DECLARE @firma nvarchar(200) = N'PROCEDURE E201.usp_EjecutarCorte @IdSolicitud bigint'+CHAR(10)+N'AS';
DECLARE @posFirma int = CHARINDEX(@firma,@sql);
DECLARE @ancla nvarchar(500) = N' UPDATE E201.ReciboReal SET Estado=''EJECUTADA'',IdAsientoContable=@asiento WHERE IdSolicitud=@IdSolicitud;'
    + CHAR(10)+N' COMMIT;'+CHAR(10)+N' SELECT @asiento AS IdAsientoContable,''CORTE_EJECUTADO'' AS Resultado;';
DECLARE @inicio int = CHARINDEX(@ancla,@sql);
IF @posFirma = 0 OR @inicio = 0
 OR CHARINDEX(@ancla,@sql,@inicio+LEN(@ancla)) > 0
    THROW 56421,N'Definición del ejecutor distinta de la revisada.',1;

DECLARE @bloque nvarchar(max) = N'
 /* E201-008 BEGIN */
 IF @Correlacion IS NULL
    SET @Correlacion = CONVERT(varchar(36),NEWID());
 IF DATALENGTH(@Correlacion) NOT BETWEEN 2 AND 128
    OR @Correlacion COLLATE Latin1_General_100_BIN2 LIKE N''%[^-A-Za-z0-9._]%''
    THROW 56421,N''Trace ID del ejecutor inválido.'',1;

 DECLARE @eventoE201 nvarchar(max) = (
    SELECT ''CON_CORTE_EJECUTADO'' codigo, ORIGINAL_LOGIN() sujeto, NULL idInterno,
           JSON_QUERY(N''["E201_Ejecutor"]'') roles, '''' origen, ''SSMS'' canal,
           @Correlacion correlacion, ''E201.ReciboReal'' tipoObjetivo,
           ''E201.ReciboReal'' tablaAfectada, CONVERT(varchar(20),@IdSolicitud) idObjetivo,
           ''Exitoso'' resultado,
           JSON_QUERY((SELECT LOWER(CONVERT(varchar(36),@corte)) idCorte, @asiento idAsientoContable,
                              ORIGINAL_LOGIN() ejecutorSql
                       FOR JSON PATH, WITHOUT_ARRAY_WRAPPER)) cambios
    FOR JSON PATH, WITHOUT_ARRAY_WRAPPER, INCLUDE_NULL_VALUES
 );
 INSERT Auditoria.EventoPendiente(IdEvento,CodigoEvento,Contenido)
 VALUES(NEWID(),''CON_CORTE_EJECUTADO'',@eventoE201);
 /* E201-008 END */';

DECLARE @commit int = CHARINDEX(CHAR(10)+N' COMMIT;',@sql,@inicio);
SET @sql = STUFF(@sql,@commit,0,@bloque);
SET @sql = REPLACE(@sql,@firma,REPLACE(@firma,N' bigint',N' bigint,@Correlacion nvarchar(max)=NULL OUTPUT'));
SET @sql = N'ALTER ' + SUBSTRING(@sql,@posFirma,LEN(@sql));
EXEC sys.sp_executesql @sql;
