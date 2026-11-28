/* E5-06: reevaluar el riesgo de un cliente ya evaluado lo pide el personal con motivo
   y lo autoriza un SUPERVISOR o ADMIN (cola E0-08). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57509, 'Falta confirmar la base destino de E5-06 (reevaluación).', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
               WHERE CodigoTransaccion = 'CLI-REEVALUAR-RIESGO')
    INSERT Seguridad.TransaccionesInterfaz
        (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion, PermisoAprobacion, EsSensible, Estado)
    VALUES ('CLI-REEVALUAR-RIESGO', N'Reabrir la evaluación de riesgo de un cliente', 'Clientes', 'cooperativa',
            N'["ADMIN","ASESOR","SUPERVISOR"]', 'clientes:aprobar', 1, 'A');
IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion = 'CLI-REEVALUAR-RIESGO'
               AND BaseObjetivo = 'cooperativa' AND RolesEjecucion = N'["ADMIN","ASESOR","SUPERVISOR"]'
               AND PermisoAprobacion = 'clientes:aprobar' AND EsSensible = 1 AND Estado = 'A')
    THROW 57509, 'La configuración de CLI-REEVALUAR-RIESGO es incompatible.', 1;

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES ('CLI_RIESGO_REEVALUACION', 'clientes', 'Sensible', 1)) AS e(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
                  WHERE CodigoEvento = e.CodigoEvento);
COMMIT TRANSACTION;
