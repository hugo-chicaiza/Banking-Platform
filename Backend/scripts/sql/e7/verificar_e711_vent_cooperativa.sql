/* CooperativaDB · solo lectura, antes y después de configurar VENT. */
SELECT DB_NAME() AS BaseActual,
       CASE WHEN CHARINDEX(N'AND t.IdCuentaDestino = @IdCuenta',
            OBJECT_DEFINITION(OBJECT_ID(N'Transacciones.usp_AutorizarOperacion', N'P'))) > 0
            THEN 1 ELSE 0 END AS CupoRecepcionE711;

SELECT c.CodigoCanal, t.CodigoTipo, t.Permitido, t.CodigoProcesamiento,
       t.PrefijoComprobante, t.CodigoTipoAsiento, t.CodigoMovimientoCaja
FROM Transacciones.TipoTransaccionCanal AS t
JOIN Canal.Canal AS c ON c.IdCanal = t.IdCanal
WHERE c.CodigoCanal = 'VENT'
ORDER BY t.CodigoTipo;

SELECT p.CodigoPlantilla, p.Version, p.VigenciaDesde, p.VigenciaHasta,
       p.Estado
FROM Contabilidad.PlantillaAsiento AS p
WHERE p.CodigoPlantilla = 'CUENTAS_TRANSFERENCIA_INTERNA'
ORDER BY p.Version;

SELECT p.Version, d.Orden, d.TipoMovimiento, d.OrigenCuenta, d.CodigoRol
FROM Contabilidad.PlantillaAsiento AS p
JOIN Contabilidad.PlantillaAsientoDetalle AS d ON d.IdPlantillaAsiento=p.IdPlantillaAsiento
WHERE p.CodigoPlantilla='CUENTAS_TRANSFERENCIA_INTERNA' AND p.Estado=1
ORDER BY p.Version,d.Orden;

SELECT ca.CodigoCanal, a.CodigoTipoTransaccion, c.IdComision, c.CodigoComision,
       a.Estado AS EstadoAsociacion, a.VigenciaDesde, a.VigenciaHasta,
       c.Estado AS EstadoTarifa, c.IdCuentaContableIngreso
FROM Transacciones.ComisionTipoTransaccion AS a
JOIN Transacciones.Comisiones AS c ON c.IdComision = a.IdComision
LEFT JOIN Canal.Canal AS ca ON ca.IdCanal = a.IdCanal
WHERE a.CodigoTipoTransaccion IN ('Transferencia_Enviada','Transferencia_Recibida')
ORDER BY a.IdCanal, a.CodigoTipoTransaccion, a.VigenciaDesde;
