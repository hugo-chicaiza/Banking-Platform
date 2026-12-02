/* E7-06 · Registro de la operación CAJA-MONETARIA en el ejecutor de aprobaciones (E0-08).
   Sello 202612021005: 202612021000 lo usa contabilidad_cierre_diario_eventos (#618) y el
   ejecutor rechaza sellos repetidos. Idempotente: si ya existe con el nombre anterior, no hace nada. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57706, 'Confirme SeguridadDB antes de registrar CAJA-MONETARIA.', 1;
BEGIN TRANSACTION;
IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
               WHERE CodigoTransaccion='CAJA-MONETARIA')
    INSERT Seguridad.TransaccionesInterfaz (
        CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion
    ) VALUES ('CAJA-MONETARIA',N'Autorizar operacion monetaria','Caja','cooperativa',
              N'["CAJERO"]','caja:aprobar-monetaria');
COMMIT;
