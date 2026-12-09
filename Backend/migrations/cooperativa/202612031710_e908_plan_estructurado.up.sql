SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57681, 'Confirme CooperativaDB para el plan estructurado.', 1;
IF OBJECT_ID(N'Credito.CreditoPlanDocumento', N'U') IS NULL
    THROW 57681, 'Falta Credito.CreditoPlanDocumento.', 1;
BEGIN TRANSACTION;
IF COL_LENGTH(N'Credito.CreditoPlanDocumento', N'PlanEstructurado') IS NULL
    ALTER TABLE Credito.CreditoPlanDocumento ADD PlanEstructurado nvarchar(max) NULL
        CONSTRAINT CK_E908_PlanEstructurado CHECK (PlanEstructurado IS NULL OR ISJSON(PlanEstructurado, OBJECT)=1);
COMMIT TRANSACTION;
