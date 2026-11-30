/* Vuelve a dejar las cuentas por producto solo para el CONTADOR. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57612, 'Confirme la base de seguridad (roles de cuentas por producto).', 1;

BEGIN TRANSACTION;
UPDATE Seguridad.TransaccionesInterfaz
SET RolesEjecucion = N'["CONTADOR"]'
WHERE CodigoTransaccion = 'CON-MAPEO' AND RolesEjecucion = N'["ADMIN","CONTADOR","SUPERVISOR"]';
COMMIT TRANSACTION;
