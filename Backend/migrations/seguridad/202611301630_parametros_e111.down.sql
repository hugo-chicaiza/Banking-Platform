SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57711, 'Falta confirmar la base destino de E1-11.', 1;
-- Los tipos de evento se conservan para consultar el historial.
