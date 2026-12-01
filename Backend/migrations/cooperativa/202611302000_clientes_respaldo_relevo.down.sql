SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57508, 'Falta confirmar la base destino de E5-08.', 1;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Clientes.ClienteRelacion', N'IdArchivoSoporteFin') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM Clientes.ClienteRelacion WHERE IdArchivoSoporteFin IS NOT NULL)
        THROW 57508, 'Existen respaldos de relevo que deben conservarse.', 1;
    ALTER TABLE Clientes.ClienteRelacion DROP COLUMN IdArchivoSoporteFin;
END;
COMMIT TRANSACTION;
