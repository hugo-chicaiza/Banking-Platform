SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57661,'Confirme CooperativaDB para E9-06.',1;
IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID(N'Credito.CreditoSolicitud')
 AND name=N'IdSolicitud' AND system_type_id=127)
    THROW 57661,'Se requiere CreditoSolicitud con clave bigint.',1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.CreditoAprobacion',N'U') IS NULL
BEGIN
    CREATE TABLE Credito.CreditoAprobacion (
        IdAprobacion bigint IDENTITY NOT NULL PRIMARY KEY,
        IdSolicitud bigint NOT NULL REFERENCES Credito.CreditoSolicitud(IdSolicitud),
        UsuarioID int NOT NULL, NivelJerarquia int NOT NULL,
        Decision varchar(10) NOT NULL CHECK(Decision IN ('APROBAR','RECHAZAR')),
        Observacion nvarchar(300) NOT NULL,
        FechaUTC datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT UQ_E906_Voto UNIQUE(IdSolicitud,UsuarioID)
    );
END;
IF COL_LENGTH(N'Credito.CreditoAprobacion',N'NivelJerarquia') IS NULL
   OR OBJECT_ID(N'Credito.UQ_E906_Voto',N'UQ') IS NULL
    THROW 57661,'CreditoAprobacion existente incompatible.',1;
IF OBJECT_ID(N'Credito.CreditoCondicionesAprobacion',N'U') IS NULL
    CREATE TABLE Credito.CreditoCondicionesAprobacion (
        IdSolicitud bigint NOT NULL PRIMARY KEY REFERENCES Credito.CreditoSolicitud(IdSolicitud),
        Monto decimal(18,2) NOT NULL CHECK(Monto>0),
        Plazo smallint NOT NULL CHECK(Plazo BETWEEN 1 AND 600),
        NivelRequerido int NOT NULL CHECK(NivelRequerido>0),
        VotosRequeridos smallint NOT NULL CHECK(VotosRequeridos>0),
        Simulacion nvarchar(max) NOT NULL CHECK(ISJSON(Simulacion)=1),
        RequiereConfirmacion bit NOT NULL,
        ConfirmadoPor int NULL, ConfirmadoUTC datetime2 NULL,
        ReferenciaAceptacion uniqueidentifier NULL,
        CHECK((ConfirmadoPor IS NULL AND ConfirmadoUTC IS NULL AND ReferenciaAceptacion IS NULL)
           OR (ConfirmadoPor IS NOT NULL AND ConfirmadoUTC IS NOT NULL AND ReferenciaAceptacion IS NOT NULL))
    );
IF COL_LENGTH(N'Credito.CreditoSolicitud',N'InicioVigenciaAprobacion') IS NULL
    ALTER TABLE Credito.CreditoSolicitud ADD InicioVigenciaAprobacion date NULL;

-- Legacy CreditoDocumento has a bigint key for older documents and requires IdCredito.
-- A plan precedes the loan, so its institutional Mongo key is linked here.
IF OBJECT_ID(N'Credito.CreditoPlanDocumento',N'U') IS NULL
    CREATE TABLE Credito.CreditoPlanDocumento (
        IdSolicitud bigint NOT NULL REFERENCES Credito.CreditoSolicitud(IdSolicitud),
        VersionPlan smallint NOT NULL CHECK(VersionPlan>0),
        ClaveDocumento varchar(32) NOT NULL UNIQUE CHECK(DATALENGTH(ClaveDocumento)=32),
        HashSha256 binary(32) NOT NULL, Tamano int NOT NULL CHECK(Tamano>0),
        FechaPlan date NOT NULL, CreadoUTC datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_E906_Plan PRIMARY KEY(IdSolicitud,VersionPlan)
    );
IF OBJECT_ID(N'Credito.CreditoPlanPendiente',N'U') IS NULL
    CREATE TABLE Credito.CreditoPlanPendiente (
        ClaveDocumento varchar(32) NOT NULL PRIMARY KEY CHECK(DATALENGTH(ClaveDocumento)=32),
        IdSolicitud bigint NOT NULL,
        CreadoUTC datetime2 NOT NULL DEFAULT SYSUTCDATETIME()
    );
EXEC sys.sp_executesql N'CREATE OR ALTER TRIGGER Credito.trg_E906_VotoInmutable
ON Credito.CreditoAprobacion AFTER UPDATE,DELETE AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS(SELECT 1 FROM deleted) THROW 57662,''El voto no se modifica ni se elimina.'',1;
END;';
IF NOT EXISTS(SELECT 1 FROM Parametros.Parametro WITH(UPDLOCK,HOLDLOCK)
    WHERE Clave='CRE_APROBACIONES_SOBRE_MAXIMO')
    INSERT Parametros.Parametro(Clave,Modulo,Descripcion,TipoDato,Unidad,ValorMinimo,ValorMaximo,EsSensible,AdmiteAgencia)
    VALUES('CRE_APROBACIONES_SOBRE_MAXIMO','Creditos',N'Votos de comite sobre el monto maximo',
           'Entero','votos',2,255,1,0);
IF EXISTS(SELECT 1 FROM Parametros.Parametro WHERE Clave='CRE_APROBACIONES_SOBRE_MAXIMO'
    AND (TipoDato<>'Entero' OR AdmiteAgencia<>0))
    THROW 57661,'El parametro de comite existente no es compatible.',1;
INSERT Parametros.ParametroValor(IdParametro,Valor,VigenciaDesde,CreadoPor)
SELECT p.IdParametro,'2','20260101',NULL FROM Parametros.Parametro p
WHERE p.Clave='CRE_APROBACIONES_SOBRE_MAXIMO'
 AND NOT EXISTS(SELECT 1 FROM Parametros.ParametroValor v WITH(UPDLOCK,HOLDLOCK)
                WHERE v.IdParametro=p.IdParametro);
COMMIT TRANSACTION;
SELECT OBJECT_ID(N'Credito.CreditoAprobacion') AS Votos,
       OBJECT_ID(N'Credito.CreditoCondicionesAprobacion') AS Condiciones,
       OBJECT_ID(N'Credito.CreditoPlanDocumento') AS PlanVersionado,
       OBJECT_ID(N'Credito.CreditoPlanPendiente') AS Recuperacion,
       COL_LENGTH(N'Credito.CreditoSolicitud',N'InicioVigenciaAprobacion') AS Vigencia;
