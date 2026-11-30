/* Cuentas por producto (2026-11-29): ADMIN y SUPERVISOR solicitan y aprueban asignaciones
   igual que el CONTADOR. Debe coincidir con cuentas_producto.operacion().roles_ejecucion. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57612, 'Confirme la base de seguridad (roles de cuentas por producto).', 1;

BEGIN TRANSACTION;
UPDATE Seguridad.TransaccionesInterfaz
SET RolesEjecucion = N'["ADMIN","CONTADOR","SUPERVISOR"]'
WHERE CodigoTransaccion = 'CON-MAPEO' AND RolesEjecucion = N'["CONTADOR"]';
IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz
               WHERE CodigoTransaccion = 'CON-MAPEO' AND RolesEjecucion = N'["ADMIN","CONTADOR","SUPERVISOR"]')
    THROW 57612, 'La operación CON-MAPEO no tiene la configuración esperada.', 1;
COMMIT TRANSACTION;
