/* CAJ · Evento de auditoría del máximo de efectivo por caja.
   El cambio de Caja.CajaFisica.LimiteEfectivoCaja pasa por la cola E1-10 con PAR-EDITAR
   (ya registrado por 202611180800_aprobaciones_catalogo) y, al aplicarse, deja el evento
   CAJ_LIMITE_EFECTIVO_ACTUALIZADO. Aquí solo se cataloga ese evento (módulo y severidad)
   para el visor de auditoría y las alertas. Exige PAR-EDITAR con la configuración que usa
   el backend (57744). Idempotente. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57743, N'Confirme SeguridadDB para el evento del máximo de efectivo por caja.', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz
               WHERE CodigoTransaccion = 'PAR-EDITAR' AND Estado = 'A'
                 AND BaseObjetivo = 'cooperativa' AND PermisoAprobacion = 'parametros:aprobar'
                 AND RolesEjecucion = N'["ADMIN"]')
    THROW 57744, N'PAR-EDITAR no está registrado como lo usa el backend.', 1;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES ('CAJ_LIMITE_EFECTIVO_ACTUALIZADO', 'caja', 'Sensible', 1))
     AS e(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
                  WHERE CodigoEvento = e.CodigoEvento);
COMMIT TRANSACTION;
