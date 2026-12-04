SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57688, 'Confirme CooperativaDB para el consentimiento E9-07.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.ConsentimientoSeguroSolicitud', N'U') IS NULL
    CREATE TABLE Credito.ConsentimientoSeguroSolicitud (
        IdSolicitud bigint NOT NULL PRIMARY KEY REFERENCES Credito.CreditoSolicitud(IdSolicitud),
        Huella char(64) NOT NULL,
        Condiciones nvarchar(max) NOT NULL CHECK (ISJSON(Condiciones,OBJECT)=1),
        RegistradoPor int NOT NULL CHECK (RegistradoPor>0),
        FechaUTC datetime2 NOT NULL DEFAULT SYSUTCDATETIME()
    );
COMMIT TRANSACTION;
