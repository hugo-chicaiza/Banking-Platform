SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 56423,'Confirme la base destino.',1;
-- E2-01 es opcional. En instalaciones sin corte instalar 004/006/007/008 antes de activar el catálogo.
IF SCHEMA_ID('E201') IS NULL RETURN;
IF OBJECT_ID('E201.usp_PlanWorkOSAuditado') IS NULL OR OBJECT_ID('Seguridad.AprobacionAplicada') IS NULL
 OR ISNULL(CHARINDEX('E201-008 BEGIN',OBJECT_DEFINITION(OBJECT_ID('E201.usp_EjecutarCorte'))),0)=0
 THROW 56423,'Se requieren E201 004, 006, 007, 008 y E0-08.',1;
BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID('E201.ConsumoE008') IS NULL
 CREATE TABLE E201.ConsumoE008(
   IdRecibo bigint PRIMARY KEY REFERENCES E201.ReciboReal(IdSolicitud),
   IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
   IdSolicitud bigint NOT NULL CHECK(IdSolicitud>0),
   HashContenido binary(32) NOT NULL,
   SujetoAprobador varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
   UNIQUE(IdOrganizacion,IdSolicitud));
EXEC(N'CREATE OR ALTER TRIGGER E201.trg_ConsumoE008 ON E201.ConsumoE008 AFTER UPDATE,DELETE AS
BEGIN THROW 56423,''El consumo es inmutable.'',1; END');
EXEC(N'CREATE OR ALTER PROCEDURE E201.usp_ValidarAprobacionCorte
 @IdSolicitud bigint,@IdPlan uniqueidentifier,@HashPlan binary(32),
 @PreparadoPor int OUTPUT,@AprobadoPor int OUTPUT,@FechaAprobacion datetime2 OUTPUT
AS THROW 56423,N''El recibo histórico solo se conserva como evidencia.'',1;');
EXEC(N'CREATE OR ALTER PROCEDURE E201.usp_AprobarCorteSSMS
 @IdPlan uniqueidentifier,@HashEsperado binary(32),@Comentario varchar(500)
AS THROW 56423,N''Aprobación exclusiva por E0-08.'',1;');
EXEC(N'CREATE OR ALTER PROCEDURE E201.usp_RevocarCorteSSMS
 @IdSolicitud bigint,@Motivo varchar(500)
AS THROW 56423,N''Revocación exclusiva por E0-08.'',1;');
EXEC(N'CREATE OR ALTER PROCEDURE E201.usp_PrepararCorte
 @IdPlan uniqueidentifier,@Contenido nvarchar(max)
AS THROW 56423,N''Preparación exclusiva por el backend.'',1;');
EXEC(N'CREATE OR ALTER PROCEDURE E201.usp_PlanWorkOS
 @Modo varchar(8),@Actor int,@Sujeto varchar(128),@Organizacion varchar(128),@IdPlan uniqueidentifier,
 @Contenido nvarchar(max)=NULL,@Hash binary(32)=NULL,@Comentario nvarchar(500)=NULL
AS
BEGIN
 SET NOCOUNT ON;
 IF @Modo IS NULL OR @Modo NOT IN (''PREPARAR'',''VER'') OR ISNULL(IS_ROLEMEMBER(''E201_ServicioWorkOS''),0)<>1
    THROW 56423,N''Aprobación exclusiva por E0-08.'',1;
 DECLARE @v binary(32),@h binary(32),@j nvarchar(max),@p int,@s varchar(128);
 SELECT @v=p.VersionObjetivo,@h=p.HashPlan,@j=p.Contenido,@p=w.Preparador,@s=w.Sujeto
 FROM E201.PlanCorte p WITH(UPDLOCK,HOLDLOCK) JOIN E201.PlanWorkOS w ON w.IdPlan=p.IdPlan
 WHERE p.IdPlan=@IdPlan AND w.Organizacion=@Organizacion;
 IF @Modo=''PREPARAR''
 BEGIN
    IF ISNULL(ISJSON(@Contenido),0)<>1 OR ISNULL(JSON_VALUE(@Contenido,''$.Alcance''),'''')<>''EFECTIVO_AHORRO''
       THROW 56401,''Plan inválido.'',1;
    SET @Contenido=JSON_MODIFY(JSON_MODIFY(@Contenido,''$.IdPlan'',CONVERT(varchar(36),@IdPlan)),''$.PreparadoPor'',@Actor);
    IF @j IS NULL
    BEGIN
       SET @j=@Contenido;
       SET @h=HASHBYTES(''SHA2_256'',@j);
       EXEC E201.usp_VersionObjetivo @v OUTPUT;
       INSERT E201.PlanCorte(IdPlan,Contenido,HashPlan,VersionObjetivo,LoginPreparador,PrincipalPreparador)
       VALUES(@IdPlan,@j,@h,@v,ORIGINAL_LOGIN(),USER_SID());
       INSERT E201.PlanWorkOS(IdPlan,Preparador,Sujeto,Organizacion) VALUES(@IdPlan,@Actor,@Sujeto,@Organizacion);
    END
    ELSE IF @p<>@Actor OR @s COLLATE Latin1_General_100_BIN2<>@Sujeto OR @h<>HASHBYTES(''SHA2_256'',@Contenido)
       THROW 56413,''No se puede sustituir el manifiesto.'',1;
 END
 IF @j IS NULL THROW 56406,''No existe el plan.'',1;
 IF @h<>HASHBYTES(''SHA2_256'',@j) THROW 56413,''Plan alterado.'',1;
 SELECT @j Contenido,CONVERT(varchar(64),@h,2) HashPlan,CONVERT(varchar(64),@v,2) VersionObjetivo;
END');
EXEC(N'CREATE OR ALTER PROCEDURE E201.usp_PlanWorkOSAuditado
 @Modo varchar(8),@Actor int,@Sujeto varchar(128),@Organizacion varchar(128),
 @IdPlan uniqueidentifier,@Contenido nvarchar(max)=NULL,@Hash binary(32)=NULL,
 @Comentario nvarchar(500)=NULL,@Correlacion varchar(64)=NULL,@Origen varchar(45)=NULL,
 @Roles nvarchar(max)=N''[]'',@Agencia varchar(3)=NULL,@Sesion varchar(64)=NULL
AS
BEGIN
 SET NOCOUNT ON; SET XACT_ABORT ON;
 IF ISNULL(IS_ROLEMEMBER(''E201_ServicioWorkOS''),0)<>1
    THROW 56420,N''La conexión no pertenece al servicio institucional.'',1;
 IF @Modo=''VER''
 BEGIN
    EXEC E201.usp_PlanWorkOS @Modo,@Actor,@Sujeto,@Organizacion,@IdPlan;
    RETURN;
 END;
 IF ISNULL(@Modo,'''')<>''PREPARAR''
    THROW 56423,N''Aprobación exclusiva por E0-08.'',1;
 IF NULLIF(@Correlacion,'''') IS NULL
    OR @Correlacion COLLATE Latin1_General_100_BIN2 LIKE ''%[^A-Za-z0-9._-]%''
    OR ISNULL(ISJSON(@Roles),0)<>1 OR LEFT(@Roles,1)<>N''[''
    THROW 56420,N''Contexto de auditoría institucional inválido.'',1;
 BEGIN TRY
    BEGIN TRANSACTION;
    DECLARE @existe bit=0;
    SELECT @existe=1 FROM E201.PlanCorte WITH(UPDLOCK,HOLDLOCK) WHERE IdPlan=@IdPlan;
    EXEC E201.usp_PlanWorkOS @Modo,@Actor,@Sujeto,@Organizacion,@IdPlan,@Contenido;
    IF @existe=0
    BEGIN
        DECLARE @evento nvarchar(max)=(SELECT ''CON_CORTE_PREPARADO'' codigo,@Sujeto sujeto,
          @Actor idInterno,@Organizacion organizacion,JSON_QUERY(@Roles) roles,@Agencia agencia,
          COALESCE(@Sesion,'''') sesion,COALESCE(@Origen,'''') origen,@Correlacion correlacion,
          ''API'' canal,''E201.PlanCorte'' tipoObjetivo,''E201.PlanCorte'' tablaAfectada,
          LOWER(CONVERT(varchar(36),@IdPlan)) idObjetivo,''Exitoso'' resultado
          FOR JSON PATH,WITHOUT_ARRAY_WRAPPER,INCLUDE_NULL_VALUES);
        INSERT Auditoria.EventoPendiente(IdEvento,CodigoEvento,Contenido) VALUES(NEWID(),''CON_CORTE_PREPARADO'',@evento);
    END;
    COMMIT;
 END TRY
 BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK;
    THROW;
 END CATCH;
END');
EXEC(N'CREATE OR ALTER PROCEDURE E201.usp_VersionE008 AS
BEGIN SET NOCOUNT ON; DECLARE @v binary(32); EXEC E201.usp_VersionObjetivo @v OUTPUT;
 SELECT CONVERT(varchar(64),@v,2) VersionObjetivo; END');
EXEC(N'CREATE OR ALTER PROCEDURE E201.usp_ComprobanteE008 @org varchar(64),@id bigint AS
BEGIN SET NOCOUNT ON;
 DECLARE @hash binary(32);
 SELECT @hash=c.HashContenido FROM E201.ConsumoE008 c
 JOIN E201.ReciboReal r ON r.IdSolicitud=c.IdRecibo AND r.Estado=''EJECUTADA''
 JOIN Seguridad.AprobacionAplicada a ON a.IdOrganizacion=c.IdOrganizacion AND a.IdSolicitud=c.IdSolicitud
 AND a.CodigoTransaccion=''CON-CORTE-E201'' AND a.HashContenido=c.HashContenido
 WHERE c.IdOrganizacion=@org AND c.IdSolicitud=@id;
 IF @hash IS NULL AND (
   EXISTS(SELECT 1 FROM E201.ConsumoE008 WHERE IdOrganizacion=@org AND IdSolicitud=@id)
   OR EXISTS(SELECT 1 FROM Seguridad.AprobacionAplicada WHERE IdOrganizacion=@org AND IdSolicitud=@id))
   THROW 56424,N''El comprobante y el recibo de ejecución no concuerdan.'',1;
 SELECT @hash HashContenido;
END');
EXEC(N'CREATE OR ALTER PROCEDURE E201.usp_ConsumirE008
 @org varchar(64),@solicitud bigint,@plan uniqueidentifier,@h binary(32),@version binary(32),@contenido binary(32),
 @preparador varchar(64),@p int,@resolutor varchar(64),@a int,@f datetime2
AS
BEGIN
 SET NOCOUNT ON; SET XACT_ABORT ON;
 DECLARE @recurso nvarchar(255)=CONCAT(''APR:'',@org,'':'',@solicitud);
 IF @@TRANCOUNT=0 OR ISNULL(APPLOCK_MODE(''public'',@recurso,''Transaction''),'''')<>''Exclusive''
    OR ISNULL(IS_ROLEMEMBER(''E201_ServicioWorkOS''),0)<>1
    THROW 56423,''Se requiere la transacción exclusiva de E0-08.'',1;
 DECLARE @j nvarchar(max),@actual binary(32),@asiento int,@corte uniqueidentifier,@fecha datetime2,@IdSolicitud bigint;
 SELECT @j=p.Contenido FROM E201.PlanCorte p WITH(UPDLOCK,HOLDLOCK)
 JOIN E201.PlanWorkOS w ON w.IdPlan=p.IdPlan
 WHERE p.IdPlan=@plan AND p.HashPlan=@h AND p.VersionObjetivo=@version
 AND w.Organizacion=@org AND w.Preparador=@p AND w.Sujeto=@preparador
 AND w.Sujeto<>@resolutor AND @p<>@a AND @f IS NOT NULL AND @solicitud>0
 AND @p=TRY_CONVERT(int,JSON_VALUE(p.Contenido,''$.PreparadoPor''));
 IF @j IS NULL OR HASHBYTES(''SHA2_256'',@j)<>@h OR EXISTS(
   SELECT 1 FROM E201.ReciboReal WHERE IdPlan=@plan)
   THROW 56413,N''Decisión incompatible o plan consumido.'',1;
 -- Espacio de recibos separado de los identificadores centrales y de ambos canales históricos.
 SELECT @IdSolicitud=ISNULL(MIN(IdSolicitud),0)-1 FROM E201.ReciboReal WITH(UPDLOCK,HOLDLOCK) WHERE IdSolicitud<0;
 INSERT E201.ReciboReal VALUES(@IdSolicitud,@plan,@p,@a,@f,@h,''AUTORIZADA'',NULL);
 INSERT E201.ConsumoE008 VALUES(@IdSolicitud,@org,@solicitud,@contenido,@resolutor);
 DECLARE @n bigint;
 SELECT @n=COUNT_BIG(*) FROM Contabilidad.CuentasContables WITH(TABLOCKX,HOLDLOCK);
 SELECT @n=COUNT_BIG(*) FROM Contabilidad.MovimientosContables WITH(TABLOCKX,HOLDLOCK);
 EXEC E201.usp_VersionObjetivo @actual OUTPUT;
 IF @actual<>@version THROW 56407,N''Objetivo cambio desde la preparacion: solicitar nueva aprobacion.'',1;
 SELECT @corte=TRY_CONVERT(uniqueidentifier,JSON_VALUE(@j,''$.IdCorte'')),
 @fecha=TRY_CONVERT(datetime2,JSON_VALUE(@j,''$.FechaCorte''));
 IF @corte IS NULL OR @fecha IS NULL THROW 56401,N''Falta identificacion del corte.'',1;
 /* 51100: padre no imputable ANTES de insertar hijas; aun SIN COMMIT. */
 EXEC E201.usp_AltaAuxiliaresEnCorte;
 INSERT E201.ControlCorte(IdCorte,CodigoAuxiliar,IdCustodio,FechaCorte,Monto,Fuente,Evidencia)
 SELECT @corte,CodigoAuxiliar,IdCustodio,@fecha,Monto,Fuente,Evidencia
 FROM OPENJSON(@j,''$.Controles'') WITH(CodigoAuxiliar varchar(8),IdCustodio varchar(60),
 Monto decimal(18,2),Fuente varchar(250),Evidencia varchar(500));
 INSERT E201.ValidacionCorte
 SELECT @corte,@fecha,Libro210135,LibroPN,LibroPJ,OperativoPN,OperativoPJ,LineasSinMapeo,EsEnsayo,Evidencia
 FROM OPENJSON(@j,''$.ConciliacionAhorro'') WITH(Libro210135 decimal(18,2),LibroPN decimal(18,2),LibroPJ decimal(18,2),
 OperativoPN decimal(18,2),OperativoPJ decimal(18,2),LineasSinMapeo int,EsEnsayo bit,Evidencia varchar(500));
 INSERT Contabilidad.AsientoContable
 (NumeroAsiento,FechaAsiento,FechaSistema,IdTipoAsiento,Origen,Concepto,TotalDebito,TotalCredito,
 Estado,IdUsuarioCreacion,IdAgencia,IdFechaContable)
 SELECT JSON_VALUE(@j,''$.NumeroAsiento''),CONVERT(date,@fecha),@fecha,t.IdTipoAsiento,''AJUSTE'',
 ''E201 corte aprobado por segunda persona'',0,0,''BORRADOR'',@p,JSON_VALUE(@j,''$.IdAgencia''),
 TRY_CONVERT(int,JSON_VALUE(@j,''$.IdFechaContable''))
 FROM Contabilidad.TiposAsiento t WHERE t.Codigo=''MANUAL_RECLASIFICACION'';
 SET @asiento=CONVERT(int,SCOPE_IDENTITY());
 INSERT E201.Reclasificacion
 (IdSolicitud,IdAsientoContable,IdCorte,PreparadoPor,AprobadoPor,FechaAprobacion,HashContenido,Estado,Alcance)
 VALUES(@IdSolicitud,@asiento,@corte,@p,@a,@f,0x00,''AUTORIZADA'',JSON_VALUE(@j,''$.Alcance''));
 ;WITH destinos AS(
 SELECT c.IdCuentaContable,c.Naturaleza,c.IdCuentaSuperior,SUM(k.Monto) AS Monto
 FROM E201.ControlCorte k JOIN Contabilidad.CuentasContables c ON c.CodigoCuenta=k.CodigoAuxiliar
 WHERE k.IdCorte=@corte GROUP BY c.IdCuentaContable,c.Naturaleza,c.IdCuentaSuperior HAVING SUM(k.Monto)>0
 ),lineas AS(
 SELECT IdCuentaContable,CASE Naturaleza WHEN ''DEUDORA'' THEN ''DEBITO'' ELSE ''CREDITO'' END AS Lado,Monto FROM destinos
 UNION ALL SELECT p.IdCuentaContable,CASE p.Naturaleza WHEN ''DEUDORA'' THEN ''CREDITO'' ELSE ''DEBITO'' END,SUM(d.Monto)
 FROM destinos d JOIN Contabilidad.CuentasContables p ON p.IdCuentaContable=d.IdCuentaSuperior
 GROUP BY p.IdCuentaContable,p.Naturaleza)
 INSERT E201.LineaReclasificacion
 SELECT @IdSolicitud,CONVERT(int,ROW_NUMBER() OVER(ORDER BY IdCuentaContable)),IdCuentaContable,Lado,Monto FROM lineas;
 EXEC E201.usp_HashInterno @IdSolicitud;
 /* Motor interno anida su transaccion. Su COMMIT NO confirma esta transaccion.
    Cualquier fallo revierte hijas, flags, controles, asiento y consumo juntos. */
 EXEC E201.usp_EjecutarReclasificacion @IdSolicitud;
 UPDATE E201.ReciboReal SET Estado=''EJECUTADA'',IdAsientoContable=@asiento WHERE IdSolicitud=@IdSolicitud;

 INSERT Seguridad.AprobacionAplicada(IdOrganizacion,IdSolicitud,HashContenido,CodigoTransaccion)
 VALUES(@org,@solicitud,@contenido,''CON-CORTE-E201'');
 DECLARE @evento nvarchar(max)=(SELECT ''CON_CORTE_EJECUTADO'' codigo,@resolutor sujeto,@a idInterno,
 @org organizacion,JSON_QUERY(''["CONTADOR"]'') roles,'''' origen,''SISTEMA'' canal,
 CONCAT(''E008-'',@solicitud) correlacion,''E201.ReciboReal'' tipoObjetivo,''E201.ReciboReal'' tablaAfectada,
 CONVERT(varchar(20),@IdSolicitud) idObjetivo,''Exitoso'' resultado,
 JSON_QUERY((SELECT @solicitud idSolicitud,LOWER(CONVERT(varchar(36),@plan)) idPlan,
 CONVERT(varchar(64),@h,2) hashPlan,LOWER(CONVERT(varchar(36),@corte)) idCorte,@asiento idAsientoContable,
 ORIGINAL_LOGIN() ejecutorSql FOR JSON PATH,WITHOUT_ARRAY_WRAPPER)) cambios
 FOR JSON PATH,WITHOUT_ARRAY_WRAPPER,INCLUDE_NULL_VALUES);
 INSERT Auditoria.EventoPendiente(IdEvento,CodigoEvento,Contenido) VALUES(NEWID(),''CON_CORTE_EJECUTADO'',@evento);
 SELECT @asiento IdAsientoContable;
END');

DENY EXECUTE ON E201.usp_AprobarCorteSSMS TO public;
DENY EXECUTE ON E201.usp_RevocarCorteSSMS TO public;
DENY EXECUTE ON E201.usp_PrepararCorte TO public;
DENY EXECUTE ON E201.usp_RegistrarAprobacionReal TO public;
DENY EXECUTE ON E201.usp_EjecutarCorte TO public;
DENY EXECUTE ON E201.usp_EjecutarReclasificacion TO public;
DENY EXECUTE ON E201.usp_AltaAuxiliaresEnCorte TO public;
DENY EXECUTE ON E201.usp_HashInterno TO public;
DENY EXECUTE ON E201.usp_PlanWorkOS TO public;
DENY INSERT,UPDATE,DELETE ON E201.PermisoWorkOS TO public;
DENY INSERT,UPDATE,DELETE ON E201.PlanCorte TO public;
DENY INSERT,UPDATE,DELETE ON E201.PlanWorkOS TO public;
DENY INSERT,UPDATE,DELETE ON E201.AutorizacionWorkOS TO public;
DENY INSERT,UPDATE,DELETE ON E201.ControlCorte TO public;
DENY INSERT,UPDATE,DELETE ON E201.ValidacionCorte TO public;
DENY INSERT,UPDATE,DELETE ON E201.Reclasificacion TO public;
DENY INSERT,UPDATE,DELETE ON E201.LineaReclasificacion TO public;
DENY INSERT,UPDATE,DELETE ON E201.ReciboReal TO public;
DENY INSERT,UPDATE,DELETE ON E201.ConsumoE008 TO public;
GRANT EXECUTE ON E201.usp_VersionE008 TO E201_ServicioWorkOS;
GRANT EXECUTE ON E201.usp_ComprobanteE008 TO E201_ServicioWorkOS;
GRANT EXECUTE ON E201.usp_ConsumirE008 TO E201_ServicioWorkOS;
GRANT EXECUTE ON E201.usp_PlanWorkOSAuditado TO E201_ServicioWorkOS;
COMMIT;
END TRY
BEGIN CATCH
 IF XACT_STATE()<>0 ROLLBACK;
 THROW;
END CATCH;
