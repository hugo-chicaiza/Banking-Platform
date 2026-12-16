SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57681, 'Confirme CooperativaDB para actualizar el estado del PDF de planes.', 1;
IF OBJECT_ID(N'Credito.CreditoPlanDocumento', N'U') IS NULL
    THROW 57681, 'Falta Credito.CreditoPlanDocumento.', 1;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Credito.CreditoPlanDocumento', N'PdfAlmacenado') IS NULL
    ALTER TABLE Credito.CreditoPlanDocumento ADD PdfAlmacenado bit NOT NULL
        CONSTRAINT DF_CreditoPlanDocumento_PdfAlmacenado DEFAULT (1) WITH VALUES;
COMMIT TRANSACTION;
