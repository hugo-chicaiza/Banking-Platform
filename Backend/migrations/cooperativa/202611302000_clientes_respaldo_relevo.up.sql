SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57508, 'Falta confirmar la base destino de E5-08.', 1;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Clientes.ClienteRelacion', N'IdArchivoSoporteFin') IS NULL
    ALTER TABLE Clientes.ClienteRelacion ADD IdArchivoSoporteFin bigint NULL;
COMMIT TRANSACTION;
