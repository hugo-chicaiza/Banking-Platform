/* SeguridadDB · solo lectura. */
SELECT CodigoTransaccion,Estado,BaseObjetivo,RolesEjecucion,PermisoAprobacion
FROM Seguridad.TransaccionesInterfaz
WHERE CodigoTransaccion='TRX-REVERSAR';

SELECT CodigoEvento,Modulo,Severidad,EnTransaccion
FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('TRX_REVERSO_SOLICITADO','TRX_REVERSO_APLICADO');
