/* SeguridadDB · solo lectura. Comprobar el catálogo de auditoría después de la migración. */
SELECT CodigoEvento, Modulo, Severidad, EnTransaccion
FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('CON_ASIENTO_AUTOMATICO','CON_CONTROL_DESCUADRE')
ORDER BY CodigoEvento;
