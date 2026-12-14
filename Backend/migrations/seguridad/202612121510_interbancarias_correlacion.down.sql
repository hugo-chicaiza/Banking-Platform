SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58210, N'Confirme la base destino interbancaria.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Seguridad.InterbancariaCorrelacion', N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Seguridad.InterbancariaCorrelacion WITH (TABLOCKX, HOLDLOCK))
        THROW 58213, N'Hay correlaciones que deben preservarse.', 1;
DROP TABLE IF EXISTS Seguridad.InterbancariaCorrelacion;
COMMIT TRANSACTION;
