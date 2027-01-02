-- multientidad: una-vez
/* Reversion del retiro del corte E2-01: CooperativaDB. Recrea la ESTRUCTURA (esquema E201,
   13 tablas, 17 procedimientos, funcion, 2 vistas, roles, permisos y la excepcion de los tres
   disparadores), tomada de linea_base/cooperativa.sql. No devuelve filas, el usuario del servicio
   de corte ni miembros de los roles: la evidencia sigue en Contabilidad.EvidenciaCorteE201, que solo se borra si esta
   vacia. Las restricciones sin nombre reciben uno nuevo. Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57970, N'Confirme la base destino (scripts/sql/multientidad/confirmar_base.sql).', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF SCHEMA_ID(N'E201') IS NULL
BEGIN
EXEC(N'CREATE SCHEMA E201 AUTHORIZATION dbo');
EXEC(N'CREATE TABLE [E201].[IdentidadCorte] (
    [PrincipalSID]          VARBINARY (85) NOT NULL,
    [NombreLogin]           NVARCHAR (128) NOT NULL,
    [UsuarioID]             INT            NOT NULL,
    [Activo]                BIT            NOT NULL,
    [AlcanceInstitucional]  BIT            NOT NULL,
    [EvidenciaVerificacion] VARCHAR (500)  NOT NULL,
    PRIMARY KEY CLUSTERED ([PrincipalSID] ASC),
    UNIQUE NONCLUSTERED ([UsuarioID] ASC)
);');
EXEC(N'CREATE TABLE [E201].[ConsumoE008] (
    [IdRecibo]        BIGINT       NOT NULL,
    [IdOrganizacion]  VARCHAR (64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    [IdSolicitud]     BIGINT       NOT NULL,
    [HashContenido]   BINARY (32)  NOT NULL,
    [SujetoAprobador] VARCHAR (64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    PRIMARY KEY CLUSTERED ([IdRecibo] ASC),
    UNIQUE NONCLUSTERED ([IdOrganizacion] ASC, [IdSolicitud] ASC)
);');
EXEC(N'CREATE TABLE [E201].[ControlCorte] (
    [IdCorte]        UNIQUEIDENTIFIER NOT NULL,
    [CodigoAuxiliar] VARCHAR (8)      NOT NULL,
    [IdCustodio]     VARCHAR (60)     NOT NULL,
    [FechaCorte]     DATETIME2 (7)    NOT NULL,
    [Monto]          DECIMAL (18, 2)  NOT NULL,
    [Fuente]         VARCHAR (250)    NOT NULL,
    [Evidencia]      VARCHAR (500)    NOT NULL,
    CONSTRAINT [PK_E201_Control] PRIMARY KEY CLUSTERED ([IdCorte] ASC, [CodigoAuxiliar] ASC, [IdCustodio] ASC)
);');
EXEC(N'CREATE TABLE [E201].[PlanWorkOS] (
    [IdPlan]       UNIQUEIDENTIFIER NOT NULL,
    [Preparador]   INT              NOT NULL,
    [Sujeto]       VARCHAR (128)    COLLATE Latin1_General_100_BIN2 NOT NULL,
    [Organizacion] VARCHAR (128)    COLLATE Latin1_General_100_BIN2 NOT NULL,
    PRIMARY KEY CLUSTERED ([IdPlan] ASC)
);');
EXEC(N'CREATE TABLE [E201].[AutorizacionSSMS] (
    [IdSolicitud]        BIGINT           IDENTITY (1, 1) NOT NULL,
    [IdPlan]             UNIQUEIDENTIFIER NOT NULL,
    [HashPlan]           BINARY (32)      NOT NULL,
    [PreparadoPor]       INT              NOT NULL,
    [AprobadoPor]        INT              NOT NULL,
    [FechaAprobacion]    DATETIME2 (7)    NOT NULL,
    [PrincipalAprobador] VARBINARY (85)   NOT NULL,
    [LoginAprobador]     NVARCHAR (128)   NOT NULL,
    [Comentario]         VARCHAR (500)    NOT NULL,
    PRIMARY KEY CLUSTERED ([IdSolicitud] ASC),
    UNIQUE NONCLUSTERED ([IdPlan] ASC)
);');
EXEC(N'CREATE TABLE [E201].[PlanCorte] (
    [IdPlan]              UNIQUEIDENTIFIER NOT NULL,
    [Contenido]           NVARCHAR (MAX)   NOT NULL,
    [HashPlan]            BINARY (32)      NOT NULL,
    [VersionObjetivo]     BINARY (32)      NOT NULL,
    [FechaPreparacion]    DATETIME2 (7)    NOT NULL,
    [LoginPreparador]     NVARCHAR (128)   NOT NULL,
    [PrincipalPreparador] VARBINARY (85)   NOT NULL,
    PRIMARY KEY CLUSTERED ([IdPlan] ASC)
);');
EXEC(N'CREATE TABLE [E201].[ReciboReal] (
    [IdSolicitud]       BIGINT           NOT NULL,
    [IdPlan]            UNIQUEIDENTIFIER NOT NULL,
    [PreparadoPor]      INT              NOT NULL,
    [AprobadoPor]       INT              NOT NULL,
    [FechaAprobacion]   DATETIME2 (7)    NOT NULL,
    [HashPlan]          BINARY (32)      NOT NULL,
    [Estado]            VARCHAR (12)     NOT NULL,
    [IdAsientoContable] INT              NULL,
    PRIMARY KEY CLUSTERED ([IdSolicitud] ASC),
    UNIQUE NONCLUSTERED ([IdPlan] ASC)
);');
EXEC(N'CREATE TABLE [E201].[AutorizacionWorkOS] (
    [IdSolicitud] BIGINT           IDENTITY (-1, -1) NOT NULL,
    [IdPlan]      UNIQUEIDENTIFIER NOT NULL,
    [HashPlan]    BINARY (32)      NOT NULL,
    [Aprobador]   INT              NOT NULL,
    [Sujeto]      VARCHAR (128)    COLLATE Latin1_General_100_BIN2 NOT NULL,
    [Fecha]       DATETIME2 (7)    NOT NULL,
    [Comentario]  NVARCHAR (500)   NOT NULL,
    PRIMARY KEY CLUSTERED ([IdSolicitud] ASC),
    UNIQUE NONCLUSTERED ([IdPlan] ASC)
);');
EXEC(N'CREATE TABLE [E201].[Reclasificacion] (
    [IdSolicitud]       BIGINT           NOT NULL,
    [IdAsientoContable] INT              NOT NULL,
    [IdCorte]           UNIQUEIDENTIFIER NOT NULL,
    [PreparadoPor]      INT              NOT NULL,
    [AprobadoPor]       INT              NOT NULL,
    [FechaAprobacion]   DATETIME2 (7)    NOT NULL,
    [HashContenido]     BINARY (32)      NOT NULL,
    [Estado]            VARCHAR (12)     NOT NULL,
    [FechaEjecucion]    DATETIME2 (7)    NULL,
    [Alcance]           VARCHAR (20)     NOT NULL,
    PRIMARY KEY CLUSTERED ([IdSolicitud] ASC),
    UNIQUE NONCLUSTERED ([IdAsientoContable] ASC)
);');
EXEC(N'CREATE TABLE [E201].[LineaReclasificacion] (
    [IdSolicitud]      BIGINT          NOT NULL,
    [Orden]            INT             NOT NULL,
    [IdCuentaContable] INT             NOT NULL,
    [TipoMovimiento]   VARCHAR (30)    NOT NULL,
    [Monto]            DECIMAL (18, 2) NOT NULL,
    PRIMARY KEY CLUSTERED ([IdSolicitud] ASC, [Orden] ASC),
    UNIQUE NONCLUSTERED ([IdSolicitud] ASC, [IdCuentaContable] ASC)
);');
EXEC(N'CREATE TABLE [E201].[RevocacionSSMS] (
    [IdSolicitud]    BIGINT         NOT NULL,
    [Fecha]          DATETIME2 (7)  NOT NULL,
    [LoginRevocador] NVARCHAR (128) NOT NULL,
    [Motivo]         VARCHAR (500)  NOT NULL,
    PRIMARY KEY CLUSTERED ([IdSolicitud] ASC)
);');
EXEC(N'CREATE TABLE [E201].[PermisoWorkOS] (
    [UsuarioID]    INT           NOT NULL,
    [Preparar]     BIT           NOT NULL,
    [Aprobar]      BIT           NOT NULL,
    [Sujeto]       VARCHAR (128) COLLATE Latin1_General_100_BIN2 NULL,
    [Organizacion] VARCHAR (128) COLLATE Latin1_General_100_BIN2 NULL,
    PRIMARY KEY CLUSTERED ([UsuarioID] ASC)
);');
EXEC(N'CREATE TABLE [E201].[ValidacionCorte] (
    [IdCorte]        UNIQUEIDENTIFIER NOT NULL,
    [FechaCorte]     DATETIME2 (7)    NOT NULL,
    [Libro210135]    DECIMAL (18, 2)  NOT NULL,
    [LibroPN]        DECIMAL (18, 2)  NOT NULL,
    [LibroPJ]        DECIMAL (18, 2)  NOT NULL,
    [OperativoPN]    DECIMAL (18, 2)  NOT NULL,
    [OperativoPJ]    DECIMAL (18, 2)  NOT NULL,
    [LineasSinMapeo] INT              NOT NULL,
    [EsEnsayo]       BIT              NOT NULL,
    [Evidencia]      VARCHAR (500)    NOT NULL,
    PRIMARY KEY CLUSTERED ([IdCorte] ASC)
);');
EXEC(N'ALTER TABLE [E201].[ConsumoE008] WITH NOCHECK
    ADD CHECK ([IdSolicitud]>(0));');
EXEC(N'ALTER TABLE [E201].[ControlCorte] WITH NOCHECK
    ADD CONSTRAINT [CK_E201_Control_Cuenta] CHECK ([CodigoAuxiliar]=''21013510'' OR [CodigoAuxiliar]=''21013505'' OR [CodigoAuxiliar]=''11010515'' OR [CodigoAuxiliar]=''11010510'' OR [CodigoAuxiliar]=''11010505'');');
EXEC(N'ALTER TABLE [E201].[ControlCorte] WITH NOCHECK
    ADD CHECK ([Monto]>=(0));');
EXEC(N'ALTER TABLE [E201].[AutorizacionSSMS] WITH NOCHECK
    ADD CONSTRAINT [CK_E201_Autorizacion_DosPersonas] CHECK ([AprobadoPor]<>[PreparadoPor]);');
EXEC(N'ALTER TABLE [E201].[PlanCorte] WITH NOCHECK
    ADD CHECK (isjson([Contenido])=(1));');
EXEC(N'ALTER TABLE [E201].[ReciboReal] WITH NOCHECK
    ADD CHECK ([Estado]=''EJECUTADA'' OR [Estado]=''AUTORIZADA'');');
EXEC(N'ALTER TABLE [E201].[ReciboReal] WITH NOCHECK
    ADD CHECK ([PreparadoPor]<>[AprobadoPor]);');
EXEC(N'ALTER TABLE [E201].[Reclasificacion] WITH NOCHECK
    ADD CHECK ([Alcance]=''EFECTIVO_AHORRO'' OR [Alcance]=''AHORRO'' OR [Alcance]=''EFECTIVO'');');
EXEC(N'ALTER TABLE [E201].[Reclasificacion] WITH NOCHECK
    ADD CONSTRAINT [CK_E201_Estado] CHECK ([Estado]=''EJECUTADA'' OR [Estado]=''EJECUTANDO'' OR [Estado]=''AUTORIZADA'');');
EXEC(N'ALTER TABLE [E201].[Reclasificacion] WITH NOCHECK
    ADD CONSTRAINT [CK_E201_DosPersonas] CHECK ([PreparadoPor]<>[AprobadoPor]);');
EXEC(N'ALTER TABLE [E201].[LineaReclasificacion] WITH NOCHECK
    ADD CHECK ([Monto]>(0));');
EXEC(N'ALTER TABLE [E201].[LineaReclasificacion] WITH NOCHECK
    ADD CHECK ([TipoMovimiento]=''CREDITO'' OR [TipoMovimiento]=''DEBITO'');');
EXEC(N'ALTER TABLE [E201].[ValidacionCorte] WITH NOCHECK
    ADD CONSTRAINT [CK_E201_Conciliado] CHECK ([Libro210135]=([LibroPN]+[LibroPJ]) AND [LibroPN]=[OperativoPN] AND [LibroPJ]=[OperativoPJ] AND [LineasSinMapeo]=(0));');
EXEC(N'ALTER TABLE [E201].[PlanCorte]
    ADD DEFAULT (sysutcdatetime()) FOR [FechaPreparacion];');
EXEC(N'ALTER TABLE [E201].[AutorizacionWorkOS]
    ADD DEFAULT (sysutcdatetime()) FOR [Fecha];');
EXEC(N'ALTER TABLE [E201].[Reclasificacion]
    ADD DEFAULT (''AUTORIZADA'') FOR [Estado];');
EXEC(N'ALTER TABLE [E201].[Reclasificacion]
    ADD DEFAULT (''EFECTIVO_AHORRO'') FOR [Alcance];');
EXEC(N'ALTER TABLE [E201].[RevocacionSSMS]
    ADD DEFAULT (sysutcdatetime()) FOR [Fecha];');
EXEC(N'CREATE UNIQUE NONCLUSTERED INDEX [UX_E201_PermisoWorkOS_Sujeto]
    ON [E201].[PermisoWorkOS]([Organizacion] ASC, [Sujeto] ASC) WHERE ([Organizacion] IS NOT NULL AND [Sujeto] IS NOT NULL);');
IF NOT EXISTS (SELECT 1 FROM sys.indexes AS i
    WHERE i.object_id = OBJECT_ID(N'Contabilidad.AsientoContable') AND i.is_unique = 1 AND i.has_filter = 0
      AND (SELECT COUNT(*) FROM sys.index_columns AS k WHERE k.object_id = i.object_id
           AND k.index_id = i.index_id AND k.key_ordinal > 0) = 1
      AND EXISTS (SELECT 1 FROM sys.index_columns AS k JOIN sys.columns AS c
           ON c.object_id = k.object_id AND c.column_id = k.column_id
           WHERE k.object_id = i.object_id AND k.index_id = i.index_id AND k.key_ordinal = 1
             AND c.name = N'IdAsientoContable'))
    ALTER TABLE Contabilidad.AsientoContable ADD CONSTRAINT UQ_AsientoContable_IdAsientoContable_Global UNIQUE NONCLUSTERED (IdAsientoContable);
IF NOT EXISTS (SELECT 1 FROM sys.indexes AS i
    WHERE i.object_id = OBJECT_ID(N'Contabilidad.CuentasContables') AND i.is_unique = 1 AND i.has_filter = 0
      AND (SELECT COUNT(*) FROM sys.index_columns AS k WHERE k.object_id = i.object_id
           AND k.index_id = i.index_id AND k.key_ordinal > 0) = 1
      AND EXISTS (SELECT 1 FROM sys.index_columns AS k JOIN sys.columns AS c
           ON c.object_id = k.object_id AND c.column_id = k.column_id
           WHERE k.object_id = i.object_id AND k.index_id = i.index_id AND k.key_ordinal = 1
             AND c.name = N'IdCuentaContable'))
    ALTER TABLE Contabilidad.CuentasContables ADD CONSTRAINT UQ_CuentasContables_IdCuentaContable_Global UNIQUE NONCLUSTERED (IdCuentaContable);
EXEC(N'ALTER TABLE [E201].[ConsumoE008] WITH CHECK
    ADD FOREIGN KEY ([IdRecibo]) REFERENCES [E201].[ReciboReal] ([IdSolicitud]);');
EXEC(N'ALTER TABLE [E201].[PlanWorkOS] WITH CHECK
    ADD FOREIGN KEY ([IdPlan]) REFERENCES [E201].[PlanCorte] ([IdPlan]);');
EXEC(N'ALTER TABLE [E201].[AutorizacionSSMS] WITH CHECK
    ADD FOREIGN KEY ([IdPlan]) REFERENCES [E201].[PlanCorte] ([IdPlan]);');
EXEC(N'ALTER TABLE [E201].[ReciboReal] WITH CHECK
    ADD CONSTRAINT [FK__ReciboRea__IdAsi__53584DE9] FOREIGN KEY ([IdAsientoContable]) REFERENCES [Contabilidad].[AsientoContable] ([IdAsientoContable]);');
EXEC(N'ALTER TABLE [E201].[ReciboReal] WITH CHECK
    ADD FOREIGN KEY ([IdPlan]) REFERENCES [E201].[PlanCorte] ([IdPlan]);');
EXEC(N'ALTER TABLE [E201].[AutorizacionWorkOS] WITH CHECK
    ADD FOREIGN KEY ([IdPlan]) REFERENCES [E201].[PlanWorkOS] ([IdPlan]);');
EXEC(N'ALTER TABLE [E201].[Reclasificacion] WITH CHECK
    ADD CONSTRAINT [FK__Reclasifi__IdAsi__544C7222] FOREIGN KEY ([IdAsientoContable]) REFERENCES [Contabilidad].[AsientoContable] ([IdAsientoContable]);');
EXEC(N'ALTER TABLE [E201].[LineaReclasificacion] WITH CHECK
    ADD CONSTRAINT [FK__LineaRecl__IdCue__507BE13E] FOREIGN KEY ([IdCuentaContable]) REFERENCES [Contabilidad].[CuentasContables] ([IdCuentaContable]);');
EXEC(N'ALTER TABLE [E201].[LineaReclasificacion] WITH CHECK
    ADD FOREIGN KEY ([IdSolicitud]) REFERENCES [E201].[Reclasificacion] ([IdSolicitud]);');
EXEC(N'ALTER TABLE [E201].[RevocacionSSMS] WITH CHECK
    ADD FOREIGN KEY ([IdSolicitud]) REFERENCES [E201].[AutorizacionSSMS] ([IdSolicitud]);');
EXEC(N'/* Un permiso de sesion NO es aprobacion. La excepcion requiere recibo protegido,
   mismo asiento BORRADOR, estado EJECUTANDO y linea exacta del manifiesto. */
CREATE   FUNCTION E201.fn_LineaAutorizada
(@Asiento int,@Cuenta int,@Lado varchar(30),@Monto decimal(18,2))
RETURNS bit
AS
BEGIN
 RETURN CASE WHEN EXISTS(
 SELECT 1 FROM E201.Reclasificacion r
 JOIN E201.LineaReclasificacion l ON l.IdSolicitud=r.IdSolicitud
 JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=r.IdAsientoContable
 WHERE r.IdAsientoContable=@Asiento AND r.Estado=''EJECUTANDO''
 AND a.Estado=''BORRADOR'' AND a.IdUsuarioCreacion=r.PreparadoPor
 AND l.IdCuentaContable=@Cuenta AND l.TipoMovimiento=@Lado AND l.Monto=@Monto)
 THEN 1 ELSE 0 END;
END;');
EXEC(N'/* Cada auxiliar representa una CLASE de custodios; no un mayor independiente
   por boveda/ATM. No repetir el saldo contable para cada IdCustodio. */
CREATE   VIEW E201.vw_ConciliacionEfectivo AS
WITH control AS (
 SELECT IdCorte,CodigoAuxiliar,MIN(FechaCorte) AS FechaCorte,
 MAX(FechaCorte) AS UltimaFechaCorte,COUNT(*) AS Custodios,SUM(Monto) AS Fisico
 FROM E201.ControlCorte WHERE CodigoAuxiliar LIKE ''110105%''
 GROUP BY IdCorte,CodigoAuxiliar
)
SELECT x.IdCorte,x.FechaCorte,x.UltimaFechaCorte,x.CodigoAuxiliar,x.Custodios,
 CONVERT(decimal(18,2),COALESCE(SUM(CASE WHEN a.Estado IN (''CONTABILIZADO'',''REVERSADO'')
 AND m.FechaHora<=x.FechaCorte THEN CASE WHEN m.TipoMovimiento=''DEBITO'' THEN m.Monto ELSE -m.Monto END
 ELSE 0 END),0)) AS ContableAlCorte,
 x.Fisico,
 CONVERT(decimal(18,2),COALESCE(SUM(CASE WHEN a.Estado IN (''CONTABILIZADO'',''REVERSADO'')
 AND m.FechaHora<=x.FechaCorte THEN CASE WHEN m.TipoMovimiento=''DEBITO'' THEN m.Monto ELSE -m.Monto END
 ELSE 0 END),0)-x.Fisico) AS Diferencia
FROM control x
JOIN Contabilidad.CuentasContables c ON c.CodigoCuenta=x.CodigoAuxiliar
LEFT JOIN Contabilidad.MovimientosContables m ON m.IdCuentaContable=c.IdCuentaContable
LEFT JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
GROUP BY x.IdCorte,x.FechaCorte,x.UltimaFechaCorte,x.CodigoAuxiliar,x.Custodios,x.Fisico;');
EXEC(N'CREATE   VIEW E201.vw_SaldoPropio AS
SELECT c.IdCuentaContable,c.CodigoCuenta,c.CodigoElemento,c.Naturaleza,
 CONVERT(decimal(18,2),COALESCE(SUM(CASE WHEN a.Estado IN (''CONTABILIZADO'',''REVERSADO'')
 THEN CASE WHEN (c.Naturaleza=''DEUDORA'' AND m.TipoMovimiento=''DEBITO'')
                 OR (c.Naturaleza=''ACREEDORA'' AND m.TipoMovimiento=''CREDITO'')
           THEN m.Monto ELSE -m.Monto END ELSE 0 END),0)) AS SaldoPropio
FROM Contabilidad.CuentasContables c
LEFT JOIN Contabilidad.MovimientosContables m ON m.IdCuentaContable=c.IdCuentaContable
LEFT JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
GROUP BY c.IdCuentaContable,c.CodigoCuenta,c.CodigoElemento,c.Naturaleza;');
EXEC(N'CREATE   PROCEDURE E201.[usp_ValidarAprobacionSSMS]
 @IdSolicitud bigint,@IdPlan uniqueidentifier,@HashPlan binary(32),
 @PreparadoPor int OUTPUT,@AprobadoPor int OUTPUT,@FechaAprobacion datetime2 OUTPUT
WITH EXECUTE AS OWNER
AS
BEGIN
 SET NOCOUNT ON;
 SELECT @PreparadoPor=NULL,@AprobadoPor=NULL,@FechaAprobacion=NULL;
 SELECT @PreparadoPor=a.PreparadoPor,@AprobadoPor=a.AprobadoPor,@FechaAprobacion=a.FechaAprobacion
 FROM E201.AutorizacionSSMS a WITH(HOLDLOCK) JOIN E201.PlanCorte p WITH(HOLDLOCK) ON p.IdPlan=a.IdPlan
 JOIN E201.IdentidadCorte ip WITH(HOLDLOCK) ON ip.PrincipalSID=p.PrincipalPreparador
 JOIN E201.IdentidadCorte ia WITH(HOLDLOCK) ON ia.PrincipalSID=a.PrincipalAprobador
 JOIN sys.database_principals pp ON pp.sid=ip.PrincipalSID
 JOIN sys.database_principals pa ON pa.sid=ia.PrincipalSID
 WHERE a.IdSolicitud=@IdSolicitud AND a.IdPlan=@IdPlan
 AND a.HashPlan=@HashPlan AND p.HashPlan=@HashPlan AND p.HashPlan=HASHBYTES(''SHA2_256'',p.Contenido)
 AND a.PreparadoPor=ip.UsuarioID AND a.AprobadoPor=ia.UsuarioID AND a.PreparadoPor<>a.AprobadoPor
 AND TRY_CONVERT(int,JSON_VALUE(p.Contenido,''$.PreparadoPor''))=a.PreparadoPor
 AND ip.Activo=1 AND ia.Activo=1 AND ip.AlcanceInstitucional=1 AND ia.AlcanceInstitucional=1
 AND ip.NombreLogin=p.LoginPreparador AND ia.NombreLogin=a.LoginAprobador
 AND p.LoginPreparador<>a.LoginAprobador AND p.PrincipalPreparador<>a.PrincipalAprobador
 AND COALESCE(IS_ROLEMEMBER(''E201_PreparadorCorte'',pp.name),0)=1
 AND COALESCE(IS_ROLEMEMBER(''E201_AprobadorCorte'',pa.name),0)=1
 AND NOT EXISTS(SELECT 1 FROM E201.RevocacionSSMS r WITH(HOLDLOCK) WHERE r.IdSolicitud=a.IdSolicitud);
 IF @PreparadoPor IS NULL OR @AprobadoPor IS NULL OR @FechaAprobacion IS NULL
  THROW 56414,N''Autorizacion real ausente, revocada, alterada o sin permiso efectivo actual.'',1;
END;');
EXEC(N'CREATE   PROCEDURE E201.usp_PrepararCorte
 @IdPlan uniqueidentifier,@Contenido nvarchar(max)
AS THROW 56423,N''Preparación exclusiva por el backend.'',1;');
EXEC(N'CREATE   PROCEDURE E201.usp_HashInterno @IdSolicitud bigint AS BEGIN
DECLARE @Asiento int,@Corte uniqueidentifier; SELECT @Asiento=IdAsientoContable,@Corte=IdCorte FROM E201.Reclasificacion WHERE IdSolicitud=@IdSolicitud;
 DECLARE @Contenido nvarchar(max)=(SELECT @IdSolicitud AS Solicitud,@Asiento AS Asiento,@Corte AS Corte,
 JSON_QUERY((SELECT a.NumeroAsiento,a.FechaAsiento,a.FechaSistema,a.IdTipoAsiento,a.Origen,a.Concepto,
 a.IdUsuarioCreacion,a.IdAgencia,a.IdConceptoContable,a.IdFechaContable,r.PreparadoPor,r.AprobadoPor,r.FechaAprobacion,r.Alcance
 FROM Contabilidad.AsientoContable a JOIN E201.Reclasificacion r ON r.IdAsientoContable=a.IdAsientoContable
 WHERE r.IdSolicitud=@IdSolicitud FOR JSON PATH,WITHOUT_ARRAY_WRAPPER)) AS Cabecera,
 JSON_QUERY((SELECT Orden,IdCuentaContable,TipoMovimiento,Monto FROM E201.LineaReclasificacion WITH(HOLDLOCK)
 WHERE IdSolicitud=@IdSolicitud ORDER BY Orden FOR JSON PATH)) AS Lineas,
 JSON_QUERY((SELECT CodigoAuxiliar,IdCustodio,FechaCorte,Monto,Fuente,Evidencia FROM E201.ControlCorte
 WHERE IdCorte=@Corte ORDER BY CodigoAuxiliar,IdCustodio FOR JSON PATH)) AS Controles,
 JSON_QUERY((SELECT FechaCorte,Libro210135,LibroPN,LibroPJ,OperativoPN,OperativoPJ,LineasSinMapeo,EsEnsayo,Evidencia
 FROM E201.ValidacionCorte WHERE IdCorte=@Corte FOR JSON PATH,WITHOUT_ARRAY_WRAPPER)) AS Conciliacion
 FOR JSON PATH,WITHOUT_ARRAY_WRAPPER);
 UPDATE E201.Reclasificacion SET HashContenido=HASHBYTES(''SHA2_256'',@Contenido) WHERE IdSolicitud=@IdSolicitud;
END;');
EXEC(N'CREATE   PROCEDURE E201.usp_EjecutarReclasificacion @IdSolicitud bigint
AS
BEGIN
 SET NOCOUNT ON;
 SET XACT_ABORT ON;
 /* La transaccion externa del corte conserva altas, flags y asiento atomicos. */
 BEGIN TRY
 BEGIN TRANSACTION;
 DECLARE @Asiento int,@Corte uniqueidentifier,@Hash binary(32),@Estado varchar(12),@Fecha datetime2,@Alcance varchar(20);
 SELECT @Asiento=IdAsientoContable,@Corte=IdCorte,@Hash=HashContenido,@Estado=Estado,@Alcance=Alcance
 FROM E201.Reclasificacion WITH(UPDLOCK,HOLDLOCK) WHERE IdSolicitud=@IdSolicitud;
 IF @Estado IS NULL THROW 56314,N''No existe recibo de aprobacion.'',1;
 IF @Estado=''EJECUTADA'' BEGIN COMMIT; SELECT @Asiento AS IdAsientoContable,''YA_EJECUTADA'' AS Resultado; RETURN; END;
 IF @Estado<>''AUTORIZADA'' THROW 56314,N''Recibo no ejecutable.'',1;
 SELECT @Fecha=MIN(FechaCorte) FROM E201.ControlCorte WITH(UPDLOCK,HOLDLOCK) WHERE IdCorte=@Corte;
 IF @Fecha IS NULL OR EXISTS(SELECT 1 FROM E201.ControlCorte WHERE IdCorte=@Corte AND FechaCorte<>@Fecha)
  THROW 56315,N''Controles de cortes distintos o ausentes.'',1;
 IF @Alcance IN (''AHORRO'',''EFECTIVO_AHORRO'') AND NOT EXISTS(SELECT 1 FROM E201.ValidacionCorte v WITH(UPDLOCK,HOLDLOCK)
 WHERE v.IdCorte=@Corte AND v.FechaCorte=@Fecha AND (v.EsEnsayo=0 OR DB_NAME() LIKE N''CooperativaDB_E201_Lab[_]%'')
 AND v.LibroPN=(SELECT SUM(Monto) FROM E201.ControlCorte WHERE IdCorte=@Corte AND CodigoAuxiliar=''21013505'')
 AND v.LibroPJ=(SELECT SUM(Monto) FROM E201.ControlCorte WHERE IdCorte=@Corte AND CodigoAuxiliar=''21013510''))
  THROW 56323,N''Ahorro bloqueado: falta evidencia conciliada del mismo corte; referencias no autorizan ejecucion.'',1;
 IF NOT EXISTS(SELECT 1 FROM Contabilidad.AsientoContable a WITH(UPDLOCK,HOLDLOCK)
 JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento=a.IdTipoAsiento
 JOIN E201.Reclasificacion r ON r.IdAsientoContable=a.IdAsientoContable
 WHERE r.IdSolicitud=@IdSolicitud AND a.Estado=''BORRADOR''
 AND a.IdUsuarioCreacion=r.PreparadoPor AND a.FechaAsiento=CONVERT(date,@Fecha)
 AND t.Codigo=''MANUAL_RECLASIFICACION'' AND t.EsManual=1 AND t.Estado=''A'')
  THROW 56316,N''Asiento distinto del autorizado o tipo no habilitado.'',1;
 IF EXISTS(SELECT 1 FROM Contabilidad.MovimientosContables WITH(UPDLOCK,HOLDLOCK) WHERE IdAsientoContable=@Asiento)
  THROW 56316,N''El borrador ya tiene movimientos.'',1;
 /* Bloqueo de escrituras contables durante revalidacion y consumo. */
 DECLARE @n bigint;
 SELECT @n=COUNT_BIG(*) FROM Contabilidad.MovimientosContables WITH(TABLOCKX,HOLDLOCK);
 SELECT @n=COUNT_BIG(*) FROM Contabilidad.CuentasContables WITH(TABLOCKX,HOLDLOCK);
 DECLARE @Contenido nvarchar(max)=(SELECT @IdSolicitud AS Solicitud,@Asiento AS Asiento,@Corte AS Corte,
 JSON_QUERY((SELECT a.NumeroAsiento,a.FechaAsiento,a.FechaSistema,a.IdTipoAsiento,a.Origen,a.Concepto,
 a.IdUsuarioCreacion,a.IdAgencia,a.IdConceptoContable,a.IdFechaContable,r.PreparadoPor,r.AprobadoPor,r.FechaAprobacion,r.Alcance
 FROM Contabilidad.AsientoContable a JOIN E201.Reclasificacion r ON r.IdAsientoContable=a.IdAsientoContable
 WHERE r.IdSolicitud=@IdSolicitud FOR JSON PATH,WITHOUT_ARRAY_WRAPPER)) AS Cabecera,
 JSON_QUERY((SELECT Orden,IdCuentaContable,TipoMovimiento,Monto FROM E201.LineaReclasificacion WITH(HOLDLOCK)
 WHERE IdSolicitud=@IdSolicitud ORDER BY Orden FOR JSON PATH)) AS Lineas,
 JSON_QUERY((SELECT CodigoAuxiliar,IdCustodio,FechaCorte,Monto,Fuente,Evidencia FROM E201.ControlCorte
 WHERE IdCorte=@Corte ORDER BY CodigoAuxiliar,IdCustodio FOR JSON PATH)) AS Controles,
 JSON_QUERY((SELECT FechaCorte,Libro210135,LibroPN,LibroPJ,OperativoPN,OperativoPJ,LineasSinMapeo,EsEnsayo,Evidencia
 FROM E201.ValidacionCorte WHERE IdCorte=@Corte FOR JSON PATH,WITHOUT_ARRAY_WRAPPER)) AS Conciliacion
 FOR JSON PATH,WITHOUT_ARRAY_WRAPPER);
 IF HASHBYTES(''SHA2_256'',@Contenido)<>@Hash THROW 56317,N''Contenido distinto del aprobado.'',1;
 /* Solo cinco destinos confirmados. No permite descargar cartera ni otras cuentas. */
 IF EXISTS(SELECT 1 FROM E201.LineaReclasificacion l JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=l.IdCuentaContable
 WHERE l.IdSolicitud=@IdSolicitud AND (c.CodigoCuenta NOT IN
 (''110105'',''210135'',''11010505'',''11010510'',''11010515'',''21013505'',''21013510'') OR c.Estado<>1
 OR (LEN(c.CodigoCuenta)=8 AND (c.EsImputable<>1 OR c.SoloAutomatica<>1))))
  THROW 56318,N''Destino no confirmado o inactivo.'',1;
 IF (SELECT COUNT(DISTINCT CodigoAuxiliar) FROM E201.ControlCorte WHERE IdCorte=@Corte)<>
 CASE @Alcance WHEN ''EFECTIVO'' THEN 3 WHEN ''AHORRO'' THEN 2 ELSE 5 END
 OR EXISTS(SELECT 1 FROM E201.ControlCorte WHERE IdCorte=@Corte AND
 ((@Alcance=''EFECTIVO'' AND CodigoAuxiliar LIKE ''210135%'') OR (@Alcance=''AHORRO'' AND CodigoAuxiliar LIKE ''110105%'')))
  THROW 56319,N''Controles incompletos o fuera del alcance; incluir ceros documentados.'',1;
 DECLARE @Esperadas TABLE(IdCuentaContable int PRIMARY KEY,TipoMovimiento varchar(30),Monto decimal(18,2));
 INSERT INTO @Esperadas
 SELECT c.IdCuentaContable,CASE WHEN c.Naturaleza=''DEUDORA'' THEN ''DEBITO'' ELSE ''CREDITO'' END,SUM(k.Monto)
 FROM E201.ControlCorte k JOIN Contabilidad.CuentasContables c ON c.CodigoCuenta=k.CodigoAuxiliar
 WHERE k.IdCorte=@Corte GROUP BY c.IdCuentaContable,c.Naturaleza HAVING SUM(k.Monto)>0;
 INSERT INTO @Esperadas
 SELECT p.IdCuentaContable,CASE WHEN p.Naturaleza=''DEUDORA'' THEN ''CREDITO'' ELSE ''DEBITO'' END,SUM(k.Monto)
 FROM E201.ControlCorte k JOIN Contabilidad.CuentasContables c ON c.CodigoCuenta=k.CodigoAuxiliar
 JOIN Contabilidad.CuentasContables p ON p.IdCuentaContable=c.IdCuentaSuperior
 WHERE k.IdCorte=@Corte GROUP BY p.IdCuentaContable,p.Naturaleza HAVING SUM(k.Monto)>0;
 IF EXISTS(SELECT IdCuentaContable,TipoMovimiento,Monto FROM @Esperadas EXCEPT
 SELECT IdCuentaContable,TipoMovimiento,Monto FROM E201.LineaReclasificacion WHERE IdSolicitud=@IdSolicitud)
 OR EXISTS(SELECT IdCuentaContable,TipoMovimiento,Monto FROM E201.LineaReclasificacion WHERE IdSolicitud=@IdSolicitud EXCEPT
 SELECT IdCuentaContable,TipoMovimiento,Monto FROM @Esperadas)
  THROW 56320,N''Manifiesto no coincide con el corte completo.'',1;
 IF EXISTS(SELECT 1 FROM E201.vw_SaldoPropio s JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=s.IdCuentaContable
 WHERE c.CodigoCuenta IN (''110105'',''210135'')
 AND EXISTS(SELECT 1 FROM E201.ControlCorte k JOIN Contabilidad.CuentasContables h ON h.CodigoCuenta=k.CodigoAuxiliar
 WHERE k.IdCorte=@Corte AND h.IdCuentaSuperior=c.IdCuentaContable) AND s.SaldoPropio<>
 COALESCE((SELECT SUM(k.Monto) FROM E201.ControlCorte k JOIN Contabilidad.CuentasContables h ON h.CodigoCuenta=k.CodigoAuxiliar
 WHERE k.IdCorte=@Corte AND h.IdCuentaSuperior=c.IdCuentaContable),0))
 OR EXISTS(SELECT 1 FROM E201.vw_SaldoPropio WHERE CodigoCuenta IN
 (''11010505'',''11010510'',''11010515'',''21013505'',''21013510'') AND SaldoPropio<>0
 AND CodigoCuenta IN (SELECT CodigoAuxiliar FROM E201.ControlCorte WHERE IdCorte=@Corte))
  THROW 56321,N''Saldos propios cambiaron o no concilian con el corte.'',1;
 DECLARE @Antes TABLE(Elemento char(1),Total decimal(38,2));
 INSERT INTO @Antes SELECT CodigoElemento,SUM(SaldoPropio) FROM E201.vw_SaldoPropio GROUP BY CodigoElemento;
 UPDATE E201.Reclasificacion SET Estado=''EJECUTANDO'' WHERE IdSolicitud=@IdSolicitud;
 INSERT INTO Contabilidad.MovimientosContables
 (IdCuentaContable,IdTransaccion,IdAgencia,TipoMovimiento,Monto,FechaHora,IdAsientoContable)
 SELECT l.IdCuentaContable,NULL,a.IdAgencia,l.TipoMovimiento,l.Monto,@Fecha,@Asiento
 FROM E201.LineaReclasificacion l JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=@Asiento
 WHERE l.IdSolicitud=@IdSolicitud;
 EXEC Contabilidad.usp_ContabilizarAsiento @IdAsientoContable=@Asiento;
 /* Saldo es acumulado de subarbol en el esquema observado. Aplicar delta a
    cuenta y ascendientes; padre conserva subtotal pero su saldo PROPIO queda 0.
    Si el sistema incorpora otro actualizador de saldos, revisar este bloque
    para evitar doble aplicacion. No se toca ninguna linea historica. */
 ;WITH delta AS (
 SELECT c.IdCuentaContable,c.IdCuentaSuperior,
 CONVERT(decimal(18,2),CASE WHEN (c.Naturaleza=''DEUDORA'' AND l.TipoMovimiento=''DEBITO'')
 OR (c.Naturaleza=''ACREEDORA'' AND l.TipoMovimiento=''CREDITO'') THEN l.Monto ELSE -l.Monto END) AS Monto
 FROM E201.LineaReclasificacion l JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=l.IdCuentaContable
 WHERE l.IdSolicitud=@IdSolicitud
 UNION ALL
 SELECT p.IdCuentaContable,p.IdCuentaSuperior,d.Monto FROM delta d
 JOIN Contabilidad.CuentasContables p ON p.IdCuentaContable=d.IdCuentaSuperior
 ), totales AS (SELECT IdCuentaContable,SUM(Monto) AS Monto FROM delta GROUP BY IdCuentaContable)
 UPDATE c SET Saldo=c.Saldo+t.Monto FROM Contabilidad.CuentasContables c JOIN totales t ON t.IdCuentaContable=c.IdCuentaContable
 OPTION(MAXRECURSION 100);
 IF EXISTS(SELECT Elemento,Total FROM @Antes EXCEPT SELECT CodigoElemento,SUM(SaldoPropio) FROM E201.vw_SaldoPropio GROUP BY CodigoElemento)
  THROW 56322,N''Cambio de total por elemento.'',1;
 IF EXISTS(SELECT 1 FROM E201.vw_SaldoPropio s WHERE CodigoCuenta IN (''110105'',''210135'') AND SaldoPropio<>0
 AND EXISTS(SELECT 1 FROM E201.ControlCorte k JOIN Contabilidad.CuentasContables h ON h.CodigoCuenta=k.CodigoAuxiliar
 WHERE k.IdCorte=@Corte AND h.IdCuentaSuperior=s.IdCuentaContable))
  THROW 56322,N''Origen con saldo propio residual.'',1;
 UPDATE E201.Reclasificacion SET Estado=''EJECUTADA'',FechaEjecucion=SYSUTCDATETIME() WHERE IdSolicitud=@IdSolicitud;
 COMMIT;
 SELECT @Asiento AS IdAsientoContable,''EJECUTADA'' AS Resultado;
 END TRY
 BEGIN CATCH
  IF XACT_STATE()<>0 ROLLBACK;
  THROW;
 END CATCH;
END;');
EXEC(N'CREATE   PROCEDURE E201.usp_VersionObjetivo @Version binary(32) OUTPUT
AS
BEGIN
 DECLARE @j nvarchar(max)=(SELECT c.IdCuentaContable,c.CodigoCuenta,c.IdCuentaSuperior,
 c.Naturaleza,c.Estado,c.EsImputable,c.EsCuentaValuacion,c.SoloAutomatica,c.Saldo,
 c.FechaModificacion,s.SaldoPropio
 FROM Contabilidad.CuentasContables c JOIN E201.vw_SaldoPropio s ON s.IdCuentaContable=c.IdCuentaContable
 WHERE c.CodigoCuenta IN (''110105'',''210135'',''11010505'',''11010510'',''11010515'',''21013505'',''21013510'')
 ORDER BY c.CodigoCuenta FOR JSON PATH);
 SET @Version=HASHBYTES(''SHA2_256'',@j);
END;');
EXEC(N'CREATE   PROCEDURE E201.usp_ContextoPreparacion
    @Agencia varchar(3), @IdPlan uniqueidentifier=NULL, @Organizacion varchar(64)=NULL
AS
BEGIN
    SET NOCOUNT ON;
    IF ISNULL(IS_ROLEMEMBER(''E201_ServicioWorkOS''),0)<>1
        THROW 56420, N''Se requiere la identidad institucional.'', 1;
    IF NOT EXISTS (
        SELECT 1 FROM Organizacion.Agencia
        WHERE IdAgencia=@Agencia AND TipoAgencia=''Matriz'' AND Estado=''A''
    ) THROW 56420, N''Se requiere una agencia Matriz activa.'', 1;

    IF @IdPlan IS NOT NULL AND EXISTS(
        SELECT 1 FROM E201.PlanCorte WITH(UPDLOCK,HOLDLOCK) WHERE IdPlan=@IdPlan
    )
    BEGIN
        SELECT p.Contenido, CONVERT(varchar(64),p.HashPlan,2) AS HashPlan,
               CONVERT(varchar(64),p.VersionObjetivo,2) AS VersionObjetivo
        FROM E201.PlanCorte p JOIN E201.PlanWorkOS w ON w.IdPlan=p.IdPlan
        WHERE p.IdPlan=@IdPlan AND w.Organizacion=@Organizacion
          AND p.HashPlan=HASHBYTES(''SHA2_256'',p.Contenido);
        RETURN;
    END;

    DECLARE @ahora datetime2=CONVERT(datetime2,SYSDATETIMEOFFSET()
        AT TIME ZONE ''SA Pacific Standard Time'');
    DECLARE @idFecha int=Contabilidad.fn_IdFechaContable(@ahora), @fecha date;
    SELECT @fecha=Fecha FROM Contabilidad.FechaContable WHERE IdFechaContable=@idFecha;
    IF @fecha IS NULL THROW 56425, N''No está configurada la fecha contable.'', 1;

    /* Elegir el CAPITAL vigente antes de filtrar los dos auxiliares de E2-01.
       Una asignaci?n de subproducto prevalece sobre la del producto y del tipo. */
    DECLARE @destinos TABLE (
        IdSubProducto int PRIMARY KEY, CodigoAuxiliar varchar(8) COLLATE DATABASE_DEFAULT
    );
    INSERT @destinos
    SELECT s.IdSubProducto, capital.CodigoCuenta
    FROM ProductosFinancieros.SubProducto s
    JOIN ProductosFinancieros.Producto p ON p.IdProducto=s.IdProducto
    JOIN ProductosFinancieros.TipoProducto tp ON tp.IdTipoProducto=p.IdTipoProducto
    CROSS APPLY (
        SELECT TOP (1) cc.CodigoCuenta
        FROM Contabilidad.ClaseCuentaProducto k
        JOIN Contabilidad.CuentaProducto v ON v.IdClase=k.IdClase
        JOIN Contabilidad.CuentasContables cc ON cc.IdCuentaContable=v.IdCuentaContable
        WHERE k.IdTipoProducto=p.IdTipoProducto AND k.CodigoRol=''CAPITAL'' AND k.Estado=''A''
          AND k.Situacion IS NULL AND k.Condicion IS NULL AND k.Tramo IS NULL
          AND v.Estado=''A'' AND v.VigenciaDesde<=@fecha
          AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta>=@fecha)
          AND (v.IdSubProducto=s.IdSubProducto OR v.IdProducto=p.IdProducto
               OR (v.IdSubProducto IS NULL AND v.IdProducto IS NULL))
        ORDER BY CASE WHEN v.IdSubProducto=s.IdSubProducto THEN 1
                      WHEN v.IdProducto=p.IdProducto THEN 2 ELSE 3 END,
                 k.Orden,k.IdClase,v.VigenciaDesde DESC,v.IdCuentaProducto DESC
    ) capital
    WHERE tp.Codigo=''CUENTA_AHORRO'' AND capital.CodigoCuenta IN (''21013505'',''21013510'');

    DECLARE @libro TABLE (
        Codigo varchar(12) COLLATE DATABASE_DEFAULT PRIMARY KEY, Saldo decimal(38,2), Lineas bigint
    );
    INSERT @libro
    SELECT COALESCE(d.CodigoAuxiliar,''SIN_MAPEO''),
           SUM(CASE WHEN m.TipoMovimiento=''CREDITO'' THEN m.Monto ELSE -m.Monto END),
           COUNT_BIG(*)
    FROM Contabilidad.MovimientosContables m
    JOIN Contabilidad.CuentasContables cc ON cc.IdCuentaContable=m.IdCuentaContable
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
    LEFT JOIN Transacciones.Transaccion t ON t.IdTransaccion=m.IdTransaccion
    LEFT JOIN Cuentas.Cuenta c ON c.IdCuenta=t.IdCuenta
    LEFT JOIN @destinos d ON d.IdSubProducto=c.IdSubProducto
    WHERE cc.CodigoCuenta=''210135'' AND a.Estado IN (''CONTABILIZADO'',''REVERSADO'')
    GROUP BY COALESCE(d.CodigoAuxiliar,''SIN_MAPEO'');

    DECLARE @custodios TABLE (
        codigoAuxiliar varchar(8) COLLATE DATABASE_DEFAULT, idCustodio varchar(60) COLLATE DATABASE_DEFAULT, nombre nvarchar(250) COLLATE DATABASE_DEFAULT,
        idAgencia varchar(3) COLLATE DATABASE_DEFAULT, saldoOperativo decimal(38,2),
        PRIMARY KEY (codigoAuxiliar,idCustodio)
    );
    INSERT @custodios
    SELECT ''11010505'', CONCAT(''BOVEDA:'',b.IdBoveda),
           CONCAT(b.CodigoBoveda,'' - Bóveda '',b.TipoBoveda), b.IdAgencia, b.SaldoActual
    FROM Boveda.Boveda b WHERE b.Estado=''A'' OR b.SaldoActual<>0
    UNION ALL
    SELECT ''11010510'', CONCAT(''JORNADA:'',j.IdJornadaCaja),
           CONCAT(c.CodigoCaja,'' - Jornada '',j.IdJornadaCaja), j.IdAgencia,
           efectivo.Saldo
    FROM Caja.JornadasCaja j
    JOIN Caja.CajaFisica c ON c.IdCajaFisica=j.IdCajaFisica
    OUTER APPLY (
        SELECT SUM(componentes.Monto) Saldo
        FROM (
            SELECT COALESCE(j.DineroInicial,0) Monto
            UNION ALL SELECT d.Monto FROM Caja.DotacionesCaja d
            WHERE d.IdJornadaCaja=j.IdJornadaCaja AND d.TipoDotacion=''ADICIONAL'' AND d.Estado<>''ANULADA''
            UNION ALL SELECT CASE WHEN t.Naturaleza=''I'' THEN m.Monto ELSE -m.Monto END
            FROM Caja.MovimientosCaja m JOIN Caja.TipoMovimientoCaja t ON t.IdTipoMovimientoCaja=m.IdTipoMovimiento
            WHERE m.IdJornadaCaja=j.IdJornadaCaja
            UNION ALL SELECT -v.Monto FROM Caja.DevolucionesCaja v
            WHERE v.IdJornadaCaja=j.IdJornadaCaja AND v.Estado=''REGISTRADA''
        ) componentes
    ) efectivo
    WHERE j.Estado=''ABIERTA'' AND j.FechaHoraCierre IS NULL
    UNION ALL
    SELECT ''11010515'', CONCAT(''ATM:'',a.IdATM), CONCAT(a.CodigoATM,'' - '',a.Ubicacion),
           a.IdAgencia, COALESCE(s.Monto,0)
    FROM ATM.ATM a
    OUTER APPLY (SELECT SUM(g.CantidadActual*d.Valor) Monto FROM ATM.Gaveta g
        JOIN Catalogo.Denominacion d ON d.IdDenominacion=g.IdDenominacion WHERE g.IdATM=a.IdATM) s;

    DECLARE @operativo TABLE (Codigo varchar(8) COLLATE DATABASE_DEFAULT PRIMARY KEY, Saldo decimal(38,2));
    INSERT @operativo
    SELECT d.CodigoAuxiliar,COALESCE(SUM(c.Saldo),0)
    FROM @destinos d LEFT JOIN Cuentas.Cuenta c ON c.IdSubProducto=d.IdSubProducto
    GROUP BY d.CodigoAuxiliar;
    INSERT @operativo
    SELECT codigoAuxiliar,SUM(saldoOperativo) FROM @custodios GROUP BY codigoAuxiliar;

    SELECT (SELECT @Agencia AS idAgencia, @idFecha AS idFechaContable, @fecha AS fechaContable,
        CONVERT(varchar(33),@ahora,126) AS fechaCaptura,
        CONVERT(varchar(45),(SELECT COALESCE(SUM(Saldo),0) FROM @libro)) AS libro210135,
        CONVERT(varchar(45), (SELECT SaldoPropio FROM E201.vw_SaldoPropio WHERE CodigoCuenta=''110105'')) AS libro110105,
        (SELECT COALESCE(SUM(Lineas),0) FROM @libro WHERE Codigo=''SIN_MAPEO'') AS lineasSinMapeo,
        JSON_QUERY((SELECT v.Codigo AS codigoAuxiliar,
            CONVERT(varchar(45),COALESCE(c.SaldoPropio,0)) AS saldoContable,
            CASE WHEN v.Codigo IN (''21013505'',''21013510'')
                 THEN CONVERT(varchar(45),COALESCE(l.Saldo,0)) END AS saldoOrigenMapeado,
            CONVERT(varchar(45),COALESCE(o.Saldo,0)) AS saldoOperativo
            FROM (VALUES (''11010505''),(''11010510''),(''11010515''),
                         (''21013505''),(''21013510'')) v(Codigo)
            LEFT JOIN E201.vw_SaldoPropio c ON c.CodigoCuenta=v.Codigo
            LEFT JOIN @operativo o ON o.Codigo=v.Codigo
            LEFT JOIN @libro l ON l.Codigo=v.Codigo
            ORDER BY v.Codigo FOR JSON PATH)) AS auxiliares,
        JSON_QUERY((SELECT codigoAuxiliar,idCustodio,nombre,idAgencia,
                    CONVERT(varchar(45),saldoOperativo) AS saldoOperativo
                    FROM @custodios ORDER BY codigoAuxiliar,idCustodio FOR JSON PATH)) AS custodios
        FOR JSON PATH,WITHOUT_ARRAY_WRAPPER) AS Contexto;
END');
EXEC(N'CREATE   PROCEDURE E201.usp_AltaAuxiliaresEnCorte AS
BEGIN
 IF @@TRANCOUNT=0 THROW 56400,N''Alta solo dentro del corte atomico.'',1;

IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID(''Contabilidad.CuentasContables'')
 AND ((name IN (''SoloAutomatica'',''EsCatalogoRegulador'') AND (TYPE_NAME(user_type_id)<>''bit'' OR is_nullable=1))
 OR (name=''Nivel'' AND is_computed<>1)))
 THROW 56302,N''Columnas E201 existentes incompatibles.'',1;
DECLARE @Altas TABLE(Codigo varchar(8) PRIMARY KEY,Padre varchar(6),Nombre varchar(150));
INSERT INTO @Altas VALUES
 (''11010505'',''110105'',''Efectivo en bovedas''),
 (''11010510'',''110105'',''Efectivo en ventanillas''),
 (''11010515'',''110105'',''Efectivo en cajeros automaticos''),
 (''21013505'',''210135'',''Ahorro a la vista persona natural''),
 (''21013510'',''210135'',''Ahorro a la vista persona juridica'');
IF (SELECT COUNT(*) FROM Contabilidad.CuentasContables WITH(UPDLOCK,HOLDLOCK)
 WHERE CodigoCuenta IN (''110105'',''210135'') AND Estado=1)<>2
 THROW 56303,N''Faltan padres activos.'',1;
IF EXISTS (SELECT 1 FROM @Altas a JOIN Contabilidad.CuentasContables c ON c.CodigoCuenta=a.Codigo
 JOIN Contabilidad.CuentasContables p ON p.CodigoCuenta=a.Padre
 WHERE c.IdCuentaSuperior<>p.IdCuentaContable OR c.IdCuentaSuperior IS NULL
 OR c.Naturaleza<>p.Naturaleza OR c.EsCuentaValuacion<>p.EsCuentaValuacion
 OR c.Estado<>p.Estado OR c.EsImputable<>1 OR c.SoloAutomatica<>1 OR c.EsCatalogoRegulador<>0)
 THROW 56304,N''Auxiliar existente incompatible: no se reemplaza.'',1;
/* 51100: primero padre no imputable; historico y saldo se conservan.
   La salida de su saldo propio se permite SOLO por el manifiesto aprobado (002).
   No se marca todo el catalogo como no imputable a ciegas. */
UPDATE Contabilidad.CuentasContables SET EsImputable=0,SoloAutomatica=1
 WHERE CodigoCuenta IN (''110105'',''210135'');
UPDATE Contabilidad.CuentasContables SET EsCatalogoRegulador=1
 WHERE CodigoCuenta IN (''110105'',''210135'');
INSERT INTO Contabilidad.CuentasContables
 (CodigoCuenta,NombreCuenta,Naturaleza,IdCuentaSuperior,Saldo,Estado,FechaCreacion,
  EsImputable,EsCuentaValuacion,SoloAutomatica,EsCatalogoRegulador)
SELECT a.Codigo,a.Nombre,p.Naturaleza,p.IdCuentaContable,0,p.Estado,
 CONVERT(datetime2,SYSDATETIMEOFFSET() AT TIME ZONE ''SA Pacific Standard Time''),
 1,p.EsCuentaValuacion,1,0
FROM @Altas a JOIN Contabilidad.CuentasContables p ON p.CodigoCuenta=a.Padre
WHERE NOT EXISTS (SELECT 1 FROM Contabilidad.CuentasContables c WITH(UPDLOCK,HOLDLOCK) WHERE c.CodigoCuenta=a.Codigo);
END;');
EXEC(N'CREATE   PROCEDURE E201.usp_AprobarCorteSSMS
 @IdPlan uniqueidentifier,@HashEsperado binary(32),@Comentario varchar(500)
AS THROW 56423,N''Aprobación exclusiva por E0-08.'',1;');
EXEC(N'CREATE   PROCEDURE E201.usp_PlanWorkOS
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
EXEC(N'CREATE   PROCEDURE E201.usp_RevocarCorteSSMS
 @IdSolicitud bigint,@Motivo varchar(500)
AS THROW 56423,N''Revocación exclusiva por E0-08.'',1;');
EXEC(N'CREATE   PROCEDURE E201.usp_ComprobanteE008 @org varchar(64),@id bigint AS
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
EXEC(N'CREATE   PROCEDURE E201.usp_ValidarAprobacionCorte
 @IdSolicitud bigint,@IdPlan uniqueidentifier,@HashPlan binary(32),
 @PreparadoPor int OUTPUT,@AprobadoPor int OUTPUT,@FechaAprobacion datetime2 OUTPUT
AS THROW 56423,N''El recibo histórico solo se conserva como evidencia.'',1;');
EXEC(N'CREATE   PROCEDURE E201.usp_VersionE008 AS
BEGIN SET NOCOUNT ON; DECLARE @v binary(32); EXEC E201.usp_VersionObjetivo @v OUTPUT;
 SELECT CONVERT(varchar(64),@v,2) VersionObjetivo; END');
EXEC(N'CREATE   PROCEDURE E201.usp_ConsumirE008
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
EXEC(N'CREATE PROCEDURE E201.usp_EjecutarCorte @IdSolicitud bigint,@Correlacion nvarchar(max)=NULL OUTPUT
AS
BEGIN
 SET NOCOUNT ON; SET XACT_ABORT ON;
 IF @@TRANCOUNT<>0 THROW 56405,N''Invocar sin transaccion previa.'',1;
 IF OBJECT_ID(''E201.usp_ValidarAprobacionCorte'',''P'') IS NULL
  THROW 56402,N''Falta validador real del corte: corte no habilitado.'',1;
 BEGIN TRY
 BEGIN TRANSACTION;
 DECLARE @plan uniqueidentifier,@j nvarchar(max),@h binary(32),@version binary(32),@actual binary(32),
 @p int,@a int,@f datetime2,@rp int,@ra int,@rf datetime2,@estado varchar(12),@asiento int,@corte uniqueidentifier,@fecha datetime2;
 SELECT @plan=IdPlan,@p=PreparadoPor,@a=AprobadoPor,@f=FechaAprobacion,@h=HashPlan,
 @estado=Estado,@asiento=IdAsientoContable FROM E201.ReciboReal WITH(UPDLOCK,HOLDLOCK) WHERE IdSolicitud=@IdSolicitud;
 IF @estado IS NULL THROW 56406,N''Recibo real no registrado.'',1;
 IF @estado=''EJECUTADA'' BEGIN COMMIT; SELECT @asiento AS IdAsientoContable,''YA_EJECUTADA'' AS Resultado; RETURN; END;
 SELECT @j=Contenido,@version=VersionObjetivo FROM E201.PlanCorte WITH(HOLDLOCK) WHERE IdPlan=@plan;
 IF @h<>HASHBYTES(''SHA2_256'',@j) THROW 56403,N''Contenido del plan alterado.'',1;
 EXEC E201.usp_ValidarAprobacionCorte @IdSolicitud,@plan,@h,@rp OUTPUT,@ra OUTPUT,@rf OUTPUT;
 IF @rp IS NULL OR @ra IS NULL OR @rf IS NULL OR @rp<>@p OR @ra<>@a OR @rf<>@f OR @rp=@ra
  THROW 56404,N''Recibo revocado o identidades distintas.'',1;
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
 /* E201-008 END */
 COMMIT;
 SELECT @asiento AS IdAsientoContable,''CORTE_EJECUTADO'' AS Resultado;
 END TRY
 BEGIN CATCH IF XACT_STATE()<>0 ROLLBACK; THROW; END CATCH;
END;');
EXEC(N'CREATE   PROCEDURE E201.usp_PlanWorkOSAuditado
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
EXEC(N'/* Validador instalado por corte_aprobacion_ssms_fuente.sql, no un flag libre:
 E201.usp_ValidarAprobacionCorte
 @IdSolicitud bigint,@IdPlan uniqueidentifier,@HashPlan binary(32),
 @PreparadoPor int OUTPUT,@AprobadoPor int OUTPUT,@FechaAprobacion datetime2 OUTPUT.
 Lee AutorizacionSSMS inmutable, verifica contenido/hash/objetivo, identidades
 vinculadas vigentes, roles SQL especificos y alcance institucional; niega
 autoaprobacion y comparte login. Revalida tambien al ejecutar.
 No implementamos este contrato con parametros "Permiso=1" ni RolesWorkOS cacheados.
 Sin definicion real instalada se rechaza con 56402. */
CREATE   PROCEDURE E201.usp_RegistrarAprobacionReal
 @IdSolicitud bigint,@IdPlan uniqueidentifier
AS
BEGIN
 SET NOCOUNT ON; SET XACT_ABORT ON;
 IF OBJECT_ID(''E201.usp_ValidarAprobacionCorte'',''P'') IS NULL
  THROW 56402,N''Falta validador real del corte: no se emite recibo.'',1;
 BEGIN TRY
 BEGIN TRANSACTION;
 DECLARE @j nvarchar(max),@h binary(32),@p int,@a int,@f datetime2;
 SELECT @j=Contenido,@h=HashPlan FROM E201.PlanCorte WITH(UPDLOCK,HOLDLOCK) WHERE IdPlan=@IdPlan;
 IF @j IS NULL OR @h<>HASHBYTES(''SHA2_256'',@j) THROW 56403,N''Plan ausente o alterado.'',1;
 EXEC E201.usp_ValidarAprobacionCorte @IdSolicitud,@IdPlan,@h,@p OUTPUT,@a OUTPUT,@f OUTPUT;
 IF @p IS NULL OR @a IS NULL OR @p=@a OR @f IS NULL
 OR @p<>TRY_CONVERT(int,JSON_VALUE(@j,''$.PreparadoPor''))
  THROW 56404,N''Identidades de aprobacion invalidas o distintas del plan.'',1;
 INSERT E201.ReciboReal VALUES(@IdSolicitud,@IdPlan,@p,@a,@f,@h,''AUTORIZADA'',NULL);
 COMMIT;
 SELECT * FROM E201.ReciboReal WHERE IdSolicitud=@IdSolicitud;
 END TRY BEGIN CATCH IF XACT_STATE()<>0 ROLLBACK; THROW; END CATCH;
END;');
EXEC(N'CREATE   TRIGGER E201.trg_ConsumoE008 ON E201.ConsumoE008 AFTER UPDATE,DELETE AS
BEGIN THROW 56423,''El consumo es inmutable.'',1; END');
EXEC(N'CREATE   TRIGGER E201.trg_PlanWorkOS_Inmutable ON E201.PlanWorkOS AFTER UPDATE,DELETE AS
BEGIN THROW 56415,N''El vínculo institucional del plan es inmutable.'',1; END;');
EXEC(N'CREATE   TRIGGER E201.trg_AutorizacionSSMS_Inmutable ON E201.AutorizacionSSMS AFTER UPDATE,DELETE AS
BEGIN THROW 56415,N''La autorizacion no se edita: registrar una revocacion.'',1; END;');
EXEC(N'CREATE   TRIGGER E201.trg_AutorizacionWorkOS_Inmutable ON E201.AutorizacionWorkOS AFTER UPDATE,DELETE AS
BEGIN THROW 56415,N''La autorización institucional es inmutable.'',1; END;');
EXEC(N'CREATE   TRIGGER E201.trg_RevocacionSSMS_Inmutable ON E201.RevocacionSSMS AFTER UPDATE,DELETE AS
BEGIN THROW 56415,N''La revocacion no se edita ni elimina.'',1; END;');
EXEC(N'ALTER TRIGGER Contabilidad.trg_MovimientosContables_NivelE201
ON Contabilidad.MovimientosContables AFTER INSERT AS
BEGIN
 SET NOCOUNT ON;
 /* E3-05 (D-17): el CUC exige registrar hasta 6 dígitos y deja libres los auxiliares; se
    registra en la cuenta del último nivel de su rama (sin hijas), tenga 4, 6 u 8 dígitos. */
 IF EXISTS(SELECT 1 FROM inserted i JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=i.IdCuentaContable
 WHERE EXISTS(SELECT 1 FROM Contabilidad.CuentasContables h WHERE h.IdCuentaSuperior=c.IdCuentaContable)
 AND E201.fn_LineaAutorizada(i.IdAsientoContable,i.IdCuentaContable,i.TipoMovimiento,i.Monto)=0)
  THROW 56311,N''Movimientos ordinarios solo en cuentas del último nivel (sin cuentas hijas).'',1;
 IF EXISTS(SELECT 1 FROM inserted i
 JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=i.IdCuentaContable
 JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=i.IdAsientoContable
 JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento=a.IdTipoAsiento
 WHERE c.SoloAutomatica=1 AND t.EsManual=1
 AND E201.fn_LineaAutorizada(i.IdAsientoContable,i.IdCuentaContable,i.TipoMovimiento,i.Monto)=0)
  THROW 56312,N''Cuenta solo automatica: asiento manual sin autorizacion de reclasificacion.'',1;
END;');
EXEC(N'ALTER TRIGGER Contabilidad.trg_MovimientosContables_CuentaImputable
        ON Contabilidad.MovimientosContables
        AFTER INSERT
        AS
        BEGIN
            SET NOCOUNT ON;
            /* CO-04: solo cuentas imputables y activas */
            IF EXISTS (SELECT 1 FROM inserted i
                       JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = i.IdCuentaContable
                       WHERE c.Estado = 0 OR (c.EsImputable = 0 AND E201.fn_LineaAutorizada(i.IdAsientoContable,i.IdCuentaContable,i.TipoMovimiento,i.Monto)=0))
                THROW 56008, N''Solo se puede registrar movimientos en cuentas contables imputables y activas.'', 1;
            /* CO-02: no se agregan líneas a un asiento contabilizado, reversado o anulado */
            IF EXISTS (SELECT 1 FROM inserted i
                       JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable = i.IdAsientoContable
                       WHERE a.Estado IN (''CONTABILIZADO'',''REVERSADO'',''ANULADO''))
                THROW 56009, N''No se pueden agregar líneas a un asiento contabilizado, reversado o anulado.'', 1;
            /* T-07: una consulta no genera líneas contables (si tiene costo, se contabiliza su Cobro_Comision) */
            IF EXISTS (SELECT 1 FROM inserted i
                       JOIN Transacciones.Transaccion t ON t.IdTransaccion = i.IdTransaccion
                       JOIN Transacciones.TipoTransaccion tt ON tt.CodigoTipo = t.TipoTransaccion
                       WHERE tt.AfectaSaldo = 0)
                THROW 56012, N''T-07: una consulta no genera asientos. Si tiene costo, se contabiliza la transacción Cobro_Comision.'', 1;
        END;');
EXEC(N'/* E2-01. Account 59 requires an authorized fiscal-close producer. */
ALTER TRIGGER Contabilidad.trg_MovimientosContables_CierreEjercicio
ON Contabilidad.MovimientosContables AFTER INSERT, UPDATE AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (
        SELECT 1
        FROM inserted i
        JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = i.IdCuentaContable
        WHERE c.CodigoCuenta = ''59''
    )
        THROW 56327, N''Cuenta reservada para el cierre autorizado del ejercicio.'', 1;

    IF EXISTS (
        SELECT 1
        FROM inserted i
        JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = i.IdCuentaContable
        WHERE LEN(c.CodigoCuenta) NOT IN (4, 6, 8, 10)
    )
        THROW 56328, N''Nivel no habilitado para imputación contable.'', 1;

    -- Las guardas de imputación existentes se ejecutan en INSERT. Un UPDATE
    -- también debe respetar la cuenta de destino y los asientos cerrados.
    IF EXISTS (SELECT 1 FROM deleted)
    BEGIN
        IF EXISTS (
            SELECT 1
            FROM Contabilidad.AsientoContable a
            WHERE a.Estado IN (''CONTABILIZADO'', ''REVERSADO'', ''ANULADO'')
              AND (EXISTS (SELECT 1 FROM deleted d WHERE d.IdAsientoContable = a.IdAsientoContable)
                OR EXISTS (SELECT 1 FROM inserted i WHERE i.IdAsientoContable = a.IdAsientoContable))
        )
            THROW 56009, N''No se pueden modificar líneas de un asiento contabilizado, reversado o anulado.'', 1;

        IF EXISTS (
            SELECT 1
            FROM inserted i
            JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = i.IdCuentaContable
            WHERE c.Estado = 0 OR (
                (c.EsImputable = 0 OR EXISTS (
                    SELECT 1 FROM Contabilidad.CuentasContables h
                    WHERE h.IdCuentaSuperior = c.IdCuentaContable
                )) AND E201.fn_LineaAutorizada(i.IdAsientoContable, i.IdCuentaContable, i.TipoMovimiento, i.Monto) = 0
            )
        )
            THROW 56008, N''Solo se puede registrar movimientos en cuentas terminales, imputables y activas.'', 1;

        IF EXISTS (
            SELECT 1
            FROM inserted i
            JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = i.IdCuentaContable
            JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable = i.IdAsientoContable
            JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento = a.IdTipoAsiento
            WHERE c.SoloAutomatica = 1 AND t.EsManual = 1
              AND E201.fn_LineaAutorizada(i.IdAsientoContable, i.IdCuentaContable, i.TipoMovimiento, i.Monto) = 0
        )
            THROW 56312, N''Cuenta solo automática: asiento manual sin autorización de reclasificación.'', 1;
    END;
END;');
IF DATABASE_PRINCIPAL_ID(N'E201_AdaptadorAprobacion') IS NULL CREATE ROLE E201_AdaptadorAprobacion;
IF DATABASE_PRINCIPAL_ID(N'E201_AprobadorCorte') IS NULL CREATE ROLE E201_AprobadorCorte;
IF DATABASE_PRINCIPAL_ID(N'E201_Ejecutor') IS NULL CREATE ROLE E201_Ejecutor;
IF DATABASE_PRINCIPAL_ID(N'E201_PreparadorCorte') IS NULL CREATE ROLE E201_PreparadorCorte;
IF DATABASE_PRINCIPAL_ID(N'E201_ServicioWorkOS') IS NULL CREATE ROLE E201_ServicioWorkOS;
EXEC(N'GRANT SELECT ON E201.ControlCorte TO E201_AdaptadorAprobacion;');
EXEC(N'GRANT SELECT ON E201.Reclasificacion TO E201_AdaptadorAprobacion;');
EXEC(N'GRANT SELECT ON E201.LineaReclasificacion TO E201_AdaptadorAprobacion;');
EXEC(N'GRANT SELECT ON E201.ValidacionCorte TO E201_AdaptadorAprobacion;');
EXEC(N'GRANT EXECUTE ON E201.usp_PrepararCorte TO E201_AdaptadorAprobacion;');
EXEC(N'GRANT EXECUTE ON E201.usp_RegistrarAprobacionReal TO E201_AdaptadorAprobacion;');
EXEC(N'GRANT EXECUTE ON E201.usp_EjecutarCorte TO E201_Ejecutor;');
EXEC(N'GRANT EXECUTE ON E201.usp_PrepararCorte TO E201_PreparadorCorte;');
EXEC(N'GRANT SELECT ON E201.PlanCorte TO E201_AprobadorCorte;');
EXEC(N'GRANT EXECUTE ON E201.usp_AprobarCorteSSMS TO E201_AprobadorCorte;');
EXEC(N'GRANT EXECUTE ON E201.usp_RevocarCorteSSMS TO E201_AprobadorCorte;');
EXEC(N'GRANT VIEW DEFINITION ON OBJECT::E201.usp_ValidarAprobacionCorte TO E201_ServicioWorkOS;');
EXEC(N'GRANT VIEW DEFINITION ON OBJECT::E201.usp_ValidarAprobacionCorte TO E201_Ejecutor;');
EXEC(N'GRANT VIEW DEFINITION ON OBJECT::E201.usp_ValidarAprobacionCorte TO E201_AprobadorCorte;');
EXEC(N'GRANT VIEW DEFINITION ON OBJECT::E201.usp_ValidarAprobacionCorte TO E201_AdaptadorAprobacion;');
EXEC(N'GRANT EXECUTE ON E201.usp_PlanWorkOSAuditado TO E201_ServicioWorkOS;');
EXEC(N'DENY EXECUTE ON E201.usp_PlanWorkOS TO E201_ServicioWorkOS;');
EXEC(N'GRANT EXECUTE ON E201.usp_VersionE008 TO E201_ServicioWorkOS;');
EXEC(N'GRANT EXECUTE ON E201.usp_ComprobanteE008 TO E201_ServicioWorkOS;');
EXEC(N'GRANT EXECUTE ON E201.usp_ConsumirE008 TO E201_ServicioWorkOS;');
EXEC(N'GRANT EXECUTE ON E201.usp_ContextoPreparacion TO E201_ServicioWorkOS;');
EXEC(N'GRANT EXECUTE ON Contabilidad.usp_GenerarNumeroAsiento TO E201_ServicioWorkOS;');
EXEC(N'DENY EXECUTE ON E201.usp_AprobarCorteSSMS TO public;');
EXEC(N'DENY EXECUTE ON E201.usp_RevocarCorteSSMS TO public;');
EXEC(N'DENY EXECUTE ON E201.usp_PrepararCorte TO public;');
EXEC(N'DENY EXECUTE ON E201.usp_RegistrarAprobacionReal TO public;');
EXEC(N'DENY EXECUTE ON E201.usp_EjecutarCorte TO public;');
EXEC(N'DENY EXECUTE ON E201.usp_EjecutarReclasificacion TO public;');
EXEC(N'DENY EXECUTE ON E201.usp_AltaAuxiliaresEnCorte TO public;');
EXEC(N'DENY EXECUTE ON E201.usp_HashInterno TO public;');
EXEC(N'DENY EXECUTE ON E201.usp_PlanWorkOS TO public;');
EXEC(N'DENY INSERT, UPDATE, DELETE ON E201.PermisoWorkOS TO public;');
EXEC(N'DENY INSERT, UPDATE, DELETE ON E201.PlanCorte TO public;');
EXEC(N'DENY INSERT, UPDATE, DELETE ON E201.PlanWorkOS TO public;');
EXEC(N'DENY INSERT, UPDATE, DELETE ON E201.AutorizacionWorkOS TO public;');
EXEC(N'DENY INSERT, UPDATE, DELETE ON E201.ControlCorte TO public;');
EXEC(N'DENY INSERT, UPDATE, DELETE ON E201.ValidacionCorte TO public;');
EXEC(N'DENY INSERT, UPDATE, DELETE ON E201.Reclasificacion TO public;');
EXEC(N'DENY INSERT, UPDATE, DELETE ON E201.LineaReclasificacion TO public;');
EXEC(N'DENY INSERT, UPDATE, DELETE ON E201.ReciboReal TO public;');
EXEC(N'DENY INSERT, UPDATE, DELETE ON E201.ConsumoE008 TO public;');
EXEC(N'IF DATABASE_PRINCIPAL_ID(N''multientidad_aplicacion'') IS NOT NULL GRANT SELECT ON E201.LineaReclasificacion TO multientidad_aplicacion;');
EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Decidir', @level0type = N'SCHEMA', @level0name = N'E201', @level1type = N'TABLE', @level1name = N'IdentidadCorte';
EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Decidir', @level0type = N'SCHEMA', @level0name = N'E201', @level1type = N'TABLE', @level1name = N'ConsumoE008';
EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Decidir', @level0type = N'SCHEMA', @level0name = N'E201', @level1type = N'TABLE', @level1name = N'ControlCorte';
EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Decidir', @level0type = N'SCHEMA', @level0name = N'E201', @level1type = N'TABLE', @level1name = N'PlanWorkOS';
EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Decidir', @level0type = N'SCHEMA', @level0name = N'E201', @level1type = N'TABLE', @level1name = N'AutorizacionSSMS';
EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Decidir', @level0type = N'SCHEMA', @level0name = N'E201', @level1type = N'TABLE', @level1name = N'PlanCorte';
EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Decidir', @level0type = N'SCHEMA', @level0name = N'E201', @level1type = N'TABLE', @level1name = N'ReciboReal';
EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Decidir', @level0type = N'SCHEMA', @level0name = N'E201', @level1type = N'TABLE', @level1name = N'AutorizacionWorkOS';
EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Decidir', @level0type = N'SCHEMA', @level0name = N'E201', @level1type = N'TABLE', @level1name = N'Reclasificacion';
EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Decidir', @level0type = N'SCHEMA', @level0name = N'E201', @level1type = N'TABLE', @level1name = N'LineaReclasificacion';
EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Decidir', @level0type = N'SCHEMA', @level0name = N'E201', @level1type = N'TABLE', @level1name = N'RevocacionSSMS';
EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Decidir', @level0type = N'SCHEMA', @level0name = N'E201', @level1type = N'TABLE', @level1name = N'PermisoWorkOS';
EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Decidir', @level0type = N'SCHEMA', @level0name = N'E201', @level1type = N'TABLE', @level1name = N'ValidacionCorte';
END;

-- La evidencia con filas no se borra
IF OBJECT_ID(N'Contabilidad.EvidenciaCorteE201', N'U') IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM sys.partitions WHERE object_id = OBJECT_ID(N'Contabilidad.EvidenciaCorteE201')
                    AND index_id IN (0, 1) AND rows > 0)
BEGIN
    IF EXISTS (SELECT 1 FROM sys.security_predicates
               WHERE target_object_id = OBJECT_ID(N'Contabilidad.EvidenciaCorteE201'))
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
            DROP FILTER PREDICATE ON Contabilidad.EvidenciaCorteE201,
            DROP BLOCK PREDICATE ON Contabilidad.EvidenciaCorteE201;');
    DROP TABLE Contabilidad.EvidenciaCorteE201;
END;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
