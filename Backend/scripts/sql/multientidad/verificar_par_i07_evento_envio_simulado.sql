/* PAR-I07.3. Catálogo de SeguridadDB, sin consultar eventos de usuarios. */
SELECT DB_NAME() AS BaseDestino;

SELECT CodigoEvento, Modulo, Severidad, EnTransaccion, Estado
FROM Auditoria.TipoEvento
WHERE CodigoEvento = 'TRX_COMPROBANTE_ENVIO_SIMULADO';
