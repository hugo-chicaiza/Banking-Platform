/* E9-15 #71. Buzón de revisiones antes de la decisión. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57999,'Confirme la base destino para E9-15.',1;
IF OBJECT_ID(N'Credito.CreditoAbonoPlan',N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoPlanDocumento',N'U') IS NULL
   OR OBJECT_ID(N'Credito.SituacionFinanciera',N'U') IS NULL
    THROW 57999,'Aplique primero E9-02, E9-06 y las versiones de E9-12.',1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.CreditoRevisionSolicitud',N'U') IS NULL
BEGIN
    CREATE TABLE Credito.CreditoRevisionSolicitud (
        IdRevision bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_E915_Revision PRIMARY KEY,
        IdCredito bigint NOT NULL REFERENCES Credito.Credito(IdCredito),
        IdSolicitud bigint NOT NULL,
        IdSituacion bigint NOT NULL REFERENCES Credito.SituacionFinanciera(IdSituacion),
        VersionPlanOrigen smallint NOT NULL,
        Referencia uniqueidentifier NOT NULL,
        Tipo varchar(18) NOT NULL,
        PlazoMeses smallint NOT NULL,
        CapitalizaInteres bit NOT NULL,
        Motivo nvarchar(300) NOT NULL,
        Capital decimal(18,2) NOT NULL,
        InteresCapitalizado decimal(18,2) NOT NULL,
        PlanPropuesto nvarchar(max) NOT NULL,
        NivelRequerido int NOT NULL,
        AprobacionesRequeridas tinyint NOT NULL,
        FechaContable date NOT NULL,
        CreadoPor int NOT NULL,
        FechaUTC datetime2(3) NOT NULL CONSTRAINT DF_E915_Revision_Fecha DEFAULT SYSUTCDATETIME(),
        Estado varchar(12) NOT NULL CONSTRAINT DF_E915_Revision_Estado DEFAULT 'PENDIENTE',
        CONSTRAINT FK_E915_Revision_PlanOrigen FOREIGN KEY(IdSolicitud,VersionPlanOrigen)
            REFERENCES Credito.CreditoPlanDocumento(IdSolicitud,VersionPlan),
        CONSTRAINT UQ_E915_Revision_Referencia UNIQUE(IdCredito,Referencia),
        CONSTRAINT CK_E915_Revision_Tipo CHECK(Tipo IN ('Refinanciacion','Reestructuracion')),
        CONSTRAINT CK_E915_Revision_Plazo CHECK(PlazoMeses BETWEEN 1 AND 600),
        CONSTRAINT CK_E915_Revision_Montos CHECK(
            Capital>0 AND InteresCapitalizado>=0 AND (CapitalizaInteres=1 OR InteresCapitalizado=0)),
        CONSTRAINT CK_E915_Revision_Plan CHECK(ISJSON(PlanPropuesto)=1),
        CONSTRAINT CK_E915_Revision_Nivel CHECK(NivelRequerido>0 AND AprobacionesRequeridas>0),
        CONSTRAINT CK_E915_Revision_Estado CHECK(Estado IN ('PENDIENTE','RECHAZADA','APLICADA'))
    );
    CREATE UNIQUE INDEX UX_E915_Revision_Pendiente ON Credito.CreditoRevisionSolicitud(IdCredito)
        WHERE Estado='PENDIENTE';
END;
COMMIT TRANSACTION;
