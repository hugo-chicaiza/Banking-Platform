/* Instalar después de E201 006 y de Auditoria.EventoPendiente de CooperativaDB.
   El servicio solo ejecuta este módulo. El recibo y el evento comparten transacción. */
IF DB_NAME() <> N'CooperativaDB' AND DB_NAME() NOT LIKE N'CooperativaDB_E201_Lab[_]%'
    THROW 56420,N'Base fuera del alcance E201.',1;
IF @@TRANCOUNT <> 0
    THROW 56420,N'Instale sin una transacción externa.',1;
IF OBJECT_ID(N'E201.usp_PlanWorkOS',N'P') IS NULL
 OR OBJECT_ID(N'Auditoria.EventoPendiente',N'U') IS NULL
 OR OBJECT_ID(N'Auditoria.trg_EP_E008_Contenido',N'TR') IS NULL
    THROW 56420,N'Instale E201 006 y la bandeja protegida E0-08.',1;

SET XACT_ABORT ON;
IF OBJECT_ID('E201.ConsumoE008','U') IS NOT NULL
    THROW 56423,N'El corte ya usa la cola E0-08.',1;
BEGIN TRY
BEGIN TRANSACTION;

EXEC(N'
CREATE OR ALTER PROCEDURE E201.usp_PlanWorkOSAuditado
    @Modo varchar(8),@Actor int,@Sujeto varchar(128),@Organizacion varchar(128),
    @IdPlan uniqueidentifier,@Contenido nvarchar(max)=NULL,@Hash binary(32)=NULL,
    @Comentario nvarchar(500)=NULL,@Correlacion varchar(64)=NULL,
    @Origen varchar(45)=NULL,@Roles nvarchar(max)=N''[]'',
    @Agencia varchar(3)=NULL,@Sesion varchar(64)=NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    IF COALESCE(IS_ROLEMEMBER(''E201_ServicioWorkOS''),0) <> 1
        THROW 56420,N''La conexión no pertenece al servicio institucional.'',1;
    IF @Modo = ''VER''
    BEGIN
        EXEC E201.usp_PlanWorkOS @Modo,@Actor,@Sujeto,@Organizacion,@IdPlan;
        RETURN;
    END;
    IF @Modo IS NULL OR @Modo NOT IN (''PREPARAR'',''APROBAR'')
       OR NULLIF(@Correlacion,'''') IS NULL
       OR @Correlacion COLLATE Latin1_General_100_BIN2 LIKE ''%[^A-Za-z0-9._-]%''
       OR COALESCE(ISJSON(@Roles),0) <> 1 OR LEFT(@Roles,1) <> N''[''
        THROW 56420,N''Contexto de auditoría institucional inválido.'',1;

    BEGIN TRY
    BEGIN TRANSACTION;
    DECLARE @Codigo varchar(40) = CASE @Modo
        WHEN ''PREPARAR'' THEN ''CON_CORTE_PREPARADO'' ELSE ''CON_CORTE_APROBADO'' END;
    DECLARE @Evento nvarchar(max) = (
        SELECT @Codigo codigo, @Sujeto sujeto, NULL idInterno, @Organizacion organizacion,
               JSON_QUERY(@Roles) roles, @Agencia agencia, COALESCE(@Sesion,'''') sesion,
               COALESCE(@Origen,'''') origen, @Correlacion correlacion, ''API'' canal,
               ''E201.PlanCorte'' tipoObjetivo, ''E201.PlanCorte'' tablaAfectada,
               CONVERT(varchar(36),@IdPlan) idObjetivo, ''Exitoso'' resultado
        FOR JSON PATH, WITHOUT_ARRAY_WRAPPER, INCLUDE_NULL_VALUES
    );
    -- El procedimiento original hace COMMIT de su nivel anidado. Su ROLLBACK
    -- también revierte este INSERT. El relevo solo ve el evento confirmado.
    INSERT Auditoria.EventoPendiente(IdEvento,CodigoEvento,Contenido)
    VALUES(NEWID(),@Codigo,@Evento);
    EXEC E201.usp_PlanWorkOS
        @Modo,@Actor,@Sujeto,@Organizacion,@IdPlan,@Contenido,@Hash,@Comentario;
    COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
        THROW;
    END CATCH;
END;');

GRANT EXECUTE ON E201.usp_PlanWorkOSAuditado TO E201_ServicioWorkOS;
DENY EXECUTE ON E201.usp_PlanWorkOS TO E201_ServicioWorkOS;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
