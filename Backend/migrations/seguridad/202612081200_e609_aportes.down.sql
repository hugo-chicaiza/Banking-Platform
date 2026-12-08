SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57791,'Confirme la base destino de E6-09.',1;

BEGIN TRANSACTION;
UPDATE Seguridad.TransaccionesInterfaz SET Estado='I' WHERE CodigoTransaccion='CTA-LIQUIDAR-APORTES';
-- Se conservan los catálogos de eventos para interpretar el historial y el relevo pendiente.
COMMIT TRANSACTION;
