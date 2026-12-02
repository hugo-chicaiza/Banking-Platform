SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')), N'')<>DB_NAME()
    THROW 57666,'Confirme CooperativaDB para E9-07.',1;
IF OBJECT_ID(N'Credito.CreditoPlanDocumento',N'U') IS NULL
    THROW 57666,'Aplique primero la migracion de planes E9-06.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.CreditoFirmaSolicitud',N'U') IS NULL
    CREATE TABLE Credito.CreditoFirmaSolicitud(
        IdSolicitud bigint NOT NULL, VersionPlan smallint NOT NULL,
        Tipo varchar(12) NOT NULL CHECK(Tipo IN ('PAGARE','CONTRATO')),
        ClaveDocumento varchar(32) NULL CHECK(ClaveDocumento IS NULL OR DATALENGTH(ClaveDocumento)=32), HashSha256 binary(32) NULL,
        ReferenciaFisica uniqueidentifier NULL,
        RegistradoPor int NOT NULL, FechaUTC datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_E907_Firma PRIMARY KEY(IdSolicitud,VersionPlan,Tipo),
        CONSTRAINT FK_E907_FirmaPlan FOREIGN KEY(IdSolicitud,VersionPlan)
            REFERENCES Credito.CreditoPlanDocumento(IdSolicitud,VersionPlan),
        CONSTRAINT CK_E907_Soporte CHECK(
            (ClaveDocumento IS NOT NULL AND HashSha256 IS NOT NULL AND ReferenciaFisica IS NULL)
            OR (ClaveDocumento IS NULL AND HashSha256 IS NULL AND ReferenciaFisica IS NOT NULL)
        )
    );
COMMIT TRANSACTION;
SELECT OBJECT_ID(N'Credito.CreditoFirmaSolicitud') AS Firmas;
