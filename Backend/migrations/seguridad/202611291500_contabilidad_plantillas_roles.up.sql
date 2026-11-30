/* Plantillas contables (2026-11-29): ADMIN y SUPERVISOR las preparan y aprueban igual que el
   CONTADOR; el AUDITOR solo consulta (eso lo decide la API, no este catálogo). Debe coincidir
   con OPERACION_PLANTILLA.roles_ejecucion en contabilidad/plantillas.py. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57611, 'Confirme la base de seguridad (roles de plantillas).', 1;

BEGIN TRANSACTION;
UPDATE Seguridad.TransaccionesInterfaz
SET RolesEjecucion = N'["ADMIN","CONTADOR","SUPERVISOR"]'
WHERE CodigoTransaccion = 'CON-PLANTILLA' AND RolesEjecucion = N'["CONTADOR"]';
IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz
               WHERE CodigoTransaccion = 'CON-PLANTILLA' AND RolesEjecucion = N'["ADMIN","CONTADOR","SUPERVISOR"]')
    THROW 57611, 'La operación CON-PLANTILLA no tiene la configuración esperada.', 1;
COMMIT TRANSACTION;
