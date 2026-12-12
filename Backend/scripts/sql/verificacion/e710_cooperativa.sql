/* CooperativaDB · solo lectura. Requisitos para activar el aporte y el pago de redención en ventanilla (E7-10). */
SELECT DB_NAME() AS BaseActual,
       CASE WHEN CHARINDEX(N'IN (''Deposito'', ''Aporte_Certificado'')',
                 OBJECT_DEFINITION(OBJECT_ID(N'Caja.trg_CuadreCaja_Totales', N'TR'))) > 0
             AND CHARINDEX(N'IN (''Retiro'', ''Redencion_Certificado'')',
                 OBJECT_DEFINITION(OBJECT_ID(N'Caja.trg_CuadreCaja_Totales', N'TR'))) > 0
            THEN 1 ELSE 0 END AS CuadreE710;

SELECT CodigoTipo, Naturaleza, Estado, AfectaSaldo
FROM Transacciones.TipoTransaccion
WHERE CodigoTipo IN ('Aporte_Certificado','Redencion_Certificado');

SELECT p.Clave, v.Valor, v.VigenciaDesde, v.VigenciaHasta, v.IdAgencia
FROM Parametros.Parametro AS p
LEFT JOIN Parametros.ParametroValor AS v ON v.IdParametro = p.IdParametro
WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_PAGO_REDENCION');

SELECT c.CodigoCanal, t.CodigoTipo, t.Permitido, t.CodigoProcesamiento,
       t.PrefijoComprobante, t.CodigoTipoAsiento, t.CodigoMovimientoCaja
FROM Transacciones.TipoTransaccionCanal AS t
JOIN Canal.Canal AS c ON c.IdCanal = t.IdCanal
WHERE t.CodigoTipo IN ('Deposito','Retiro','Aporte_Certificado','Redencion_Certificado')
ORDER BY c.CodigoCanal, t.CodigoTipo;

SELECT p.CodigoPlantilla, p.Version, p.VigenciaDesde, p.VigenciaHasta, p.Estado,
       d.Orden, d.TipoMovimiento, d.OrigenCuenta, d.CodigoRol
FROM Contabilidad.PlantillaAsiento AS p
LEFT JOIN Contabilidad.PlantillaAsientoDetalle AS d ON d.IdPlantillaAsiento = p.IdPlantillaAsiento
WHERE p.CodigoPlantilla IN ('APORTE_CERTIFICADO', 'APORTE_REDENCION_CAJA')
ORDER BY p.Version, d.Orden;

SELECT sp.CodigoSubProducto, sp.Estado
FROM ProductosFinancieros.SubProducto AS sp
WHERE sp.CodigoSubProducto = 'APO001-STD';
