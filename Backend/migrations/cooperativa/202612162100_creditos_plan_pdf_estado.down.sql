SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57681, 'Confirme CooperativaDB para revertir el estado del PDF de planes.', 1;
IF COL_LENGTH(N'Credito.CreditoPlanDocumento', N'PdfAlmacenado') IS NULL
    RETURN;

BEGIN TRANSACTION;
EXEC sys.sp_executesql N'
    IF EXISTS(SELECT 1 FROM Credito.CreditoPlanDocumento WITH (TABLOCKX, HOLDLOCK) WHERE PdfAlmacenado=0)
        THROW 57681, ''La reversión perdería el estado de planes cuyo PDF no se guardó.'', 1;';
ALTER TABLE Credito.CreditoPlanDocumento DROP CONSTRAINT DF_CreditoPlanDocumento_PdfAlmacenado;
ALTER TABLE Credito.CreditoPlanDocumento DROP COLUMN PdfAlmacenado;
COMMIT TRANSACTION;
