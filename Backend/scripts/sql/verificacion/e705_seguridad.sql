/* SeguridadDB · solo lectura. Antes y después de 202612081510_e705_eventos_comision. */
SELECT DB_NAME() AS Base,v.CodigoEvento,e.Modulo,e.Severidad,e.EnTransaccion,
       CASE WHEN e.CodigoEvento IS NULL THEN 'SIN APLICAR'
            WHEN e.Modulo='transacciones' AND e.Severidad='Sensible' AND e.EnTransaccion=1 THEN 'OK'
            ELSE 'REVISAR' END AS Migracion
FROM (VALUES ('TRX_COMISION_COBRADA'),('TRX_COMISION_EXONERADA')) AS v(CodigoEvento)
LEFT JOIN Auditoria.TipoEvento AS e ON e.CodigoEvento=v.CodigoEvento;
