/* SeguridadDB · solo lectura. */
SELECT CodigoTransaccion, BaseObjetivo, RolesEjecucion, PermisoAprobacion
FROM Seguridad.TransaccionesInterfaz
WHERE CodigoTransaccion = 'CAJA-MONETARIA';

SELECT CodigoEvento, Modulo, Severidad, EnTransaccion
FROM Auditoria.TipoEvento
WHERE CodigoEvento = 'CAJ_TRANSFERENCIA';
