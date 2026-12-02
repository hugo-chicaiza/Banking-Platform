SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')), N'')<>DB_NAME()
    THROW 57668,'Confirme la base cooperativa para evidencias E9-07.',1;
IF OBJECT_ID(N'Credito.CreditoPlanDocumento',N'U') IS NULL
    THROW 57668,'Se requiere la tabla de planes versionados E9-06.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.CreditoEvidenciaDesembolso',N'U') IS NULL
    CREATE TABLE Credito.CreditoEvidenciaDesembolso(
        IdSolicitud bigint NOT NULL,
        VersionPlan smallint NOT NULL,
        Tipo varchar(22) NOT NULL,
        Referencia uniqueidentifier NOT NULL,
        VersionCondiciones int NULL,
        RegistradoPor int NOT NULL,
        Agencia varchar(3) NOT NULL CHECK(DATALENGTH(Agencia)=3),
        FechaUTC datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_E907_Evidencia PRIMARY KEY(IdSolicitud,VersionPlan,Tipo,Referencia),
        CONSTRAINT FK_E907_EvidenciaPlan FOREIGN KEY(IdSolicitud,VersionPlan)
            REFERENCES Credito.CreditoPlanDocumento(IdSolicitud,VersionPlan),
        CONSTRAINT CK_E907_EvidenciaTipo CHECK (
            (Tipo='GARANTIA_CONSTITUIDA' AND VersionCondiciones IS NULL)
            OR (Tipo='SEGURO_ACEPTADO' AND VersionCondiciones IS NOT NULL
                AND VersionCondiciones > 0)
        )
    );
COMMIT TRANSACTION;
SELECT OBJECT_ID(N'Credito.CreditoEvidenciaDesembolso',N'U') AS Evidencias;
