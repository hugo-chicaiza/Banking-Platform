/* SeguridadDB · solo lectura. Eventos del aporte y del pago de redención en ventanilla (E7-10). */
SELECT CodigoEvento, Modulo, Severidad, EnTransaccion
FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('CAJ_APORTE', 'CAJ_PAGO_REDENCION');
