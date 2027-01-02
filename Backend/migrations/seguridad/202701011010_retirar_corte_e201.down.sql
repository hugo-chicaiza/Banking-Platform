-- multientidad: una-vez
/* Reversion del retiro del corte E2-01 en SeguridadDB: reactiva CON-CORTE-E201. Repetible. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57977, N'Confirme la base de seguridad.', 1;

UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'A'
WHERE CodigoTransaccion = 'CON-CORTE-E201' AND Estado = 'I';
