SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57689, 'Confirme CooperativaDB para el consentimiento del plan aprobado.', 1;
IF OBJECT_ID(N'Credito.ConsentimientoSeguroSolicitud', N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoPlanDocumento', N'U') IS NULL
    THROW 57689, 'Faltan las migraciones de consentimiento y planes.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.ConsentimientoSeguroPlan', N'U') IS NULL
    CREATE TABLE Credito.ConsentimientoSeguroPlan (
        IdSolicitud bigint NOT NULL,
        VersionPlan smallint NOT NULL,
        Huella char(64) NOT NULL,
        Condiciones nvarchar(max) NOT NULL CHECK (ISJSON(Condiciones, OBJECT)=1),
        ReferenciaAceptacion uniqueidentifier NULL,
        RegistradoPor int NULL,
        FechaUTC datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_ConsentimientoSeguroPlan PRIMARY KEY(IdSolicitud,VersionPlan),
        CONSTRAINT FK_ConsentimientoSeguroPlan_Version FOREIGN KEY(IdSolicitud,VersionPlan)
            REFERENCES Credito.CreditoPlanDocumento(IdSolicitud,VersionPlan),
        CONSTRAINT CK_ConsentimientoSeguroPlan_Origen CHECK (
            (ReferenciaAceptacion IS NULL AND RegistradoPor IS NULL)
            OR (ReferenciaAceptacion IS NOT NULL AND RegistradoPor IS NOT NULL AND RegistradoPor>0)
        )
    );
COMMIT TRANSACTION;
