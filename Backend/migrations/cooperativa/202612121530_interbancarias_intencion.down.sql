SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 58220,N'Confirme la base destino interbancaria.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.IntencionInterbancaria',N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Transacciones.IntencionInterbancaria WITH(TABLOCKX,HOLDLOCK))
        THROW 58223,N'Hay intenciones y efectos que deben preservarse.',1;
DROP TABLE IF EXISTS Transacciones.IntencionInterbancaria;
COMMIT TRANSACTION;
