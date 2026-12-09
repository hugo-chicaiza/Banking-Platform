/* SeguridadDB · solo lectura. Antes y después de 202612081500_e707_eventos_comprobante. */
SELECT DB_NAME() AS Base,v.CodigoEvento,e.Modulo,e.Severidad,e.EnTransaccion,
       CASE WHEN e.CodigoEvento IS NULL THEN 'SIN APLICAR'
            WHEN e.Modulo='transacciones' AND e.Severidad=v.Severidad AND e.EnTransaccion=1 THEN 'OK'
            ELSE 'REVISAR' END AS Migracion
FROM (VALUES ('TRX_COMPROBANTE_IMPRESO','Informativo'),('TRX_COMPROBANTE_REIMPRESO','Sensible')) AS v(CodigoEvento,Severidad)
LEFT JOIN Auditoria.TipoEvento AS e ON e.CodigoEvento=v.CodigoEvento;
