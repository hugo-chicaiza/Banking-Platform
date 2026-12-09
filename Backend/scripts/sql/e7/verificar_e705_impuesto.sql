/* E7-05 (D-18) · CooperativaDB · Solo lectura. Qué rige en @Fecha y qué falta para activar. */
DECLARE @Fecha date = CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE 'SA Pacific Standard Time');
-- SET @Fecha = '<AAAA-MM-DD>';

-- 1. Comisiones que se pueden cobrar, por canal.
SELECT CodigoCanal, IdComision, CodigoComision, Tratamiento, TarifaIncluyeImpuesto, VigenciaDesde,
    CASE WHEN IdComisionImpuesto IS NULL THEN 'FALTA' WHEN IdSolicitud < 0 THEN 'OK (acta)' ELSE 'OK (E0-08)' END AS Estado
FROM (
    SELECT DISTINCT c.IdComision, c.CodigoComision, ca.CodigoCanal, i.IdComisionImpuesto, i.Tratamiento, i.TarifaIncluyeImpuesto, i.VigenciaDesde, i.IdSolicitud
    FROM Transacciones.Comisiones c
    JOIN Transacciones.ComisionValor v ON v.IdComision = c.IdComision AND v.VigenciaDesde <= @Fecha AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta > @Fecha)
    JOIN Transacciones.ComisionTipoTransaccion a ON a.IdComision = c.IdComision AND a.IdCanal = c.IdCanal AND a.Estado = 'A'
     AND a.VigenciaDesde <= @Fecha AND (a.VigenciaHasta IS NULL OR a.VigenciaHasta > @Fecha)
    JOIN Canal.Canal ca ON ca.IdCanal = c.IdCanal
    LEFT JOIN Transacciones.ComisionImpuesto i ON i.IdComision = c.IdComision AND i.VigenciaDesde <= @Fecha AND (i.VigenciaHasta IS NULL OR i.VigenciaHasta > @Fecha)
    WHERE c.Estado = 'A') x ORDER BY CodigoCanal, CodigoComision;

-- 2. Porcentaje y función.
SELECT p.Clave, v.Valor, v.VigenciaDesde, v.VigenciaHasta,
    CASE WHEN p.Clave = 'FUNCION_COMISION_IMPUESTO' THEN CASE WHEN v.Valor = 'true' THEN 'ENCENDIDA' ELSE 'APAGADA' END
         WHEN v.IdParametroValor IS NULL THEN 'FALTA' WHEN v.IdSolicitud IS NULL THEN 'SIN APROBACION'
         WHEN v.IdSolicitud < 0 THEN 'OK (acta)' ELSE 'OK (E0-08)' END AS Estado
FROM Parametros.Parametro p
LEFT JOIN Parametros.ParametroValor v ON v.IdParametro = p.IdParametro AND v.Estado = 'A' AND v.IdAgencia IS NULL
 AND v.VigenciaDesde <= @Fecha AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @Fecha)
WHERE p.Clave IN ('FUNCION_COMISION_IMPUESTO', 'TRX_IMPUESTO_COMISION_PORCENTAJE');

-- 3. Plantilla que usará el motor: IMPUESTO debe estar al débito y al crédito.
SELECT p.Version, p.VigenciaDesde, p.AprobadoPor, d.Orden, d.TipoMovimiento, d.ComponenteImporte, d.OrigenCuenta, d.CodigoRol, c.CodigoCuenta
FROM (SELECT TOP (1) p.IdPlantillaAsiento, p.Version, p.VigenciaDesde, p.AprobadoPor FROM Contabilidad.PlantillaAsiento p
    JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento = p.IdTipoAsiento AND t.Estado = 'A' AND t.EsManual = 0
    WHERE p.CodigoPlantilla = 'CUENTAS_COMISION' AND p.Estado = 1 AND p.VigenciaDesde <= @Fecha AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta >= @Fecha)
    ORDER BY p.VigenciaDesde DESC, p.Version DESC) p
JOIN Contabilidad.PlantillaAsientoDetalle d ON d.IdPlantillaAsiento = p.IdPlantillaAsiento
LEFT JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = d.IdCuentaContable
ORDER BY d.Orden;

-- 4. Historial completo de tratamientos.
SELECT * FROM Transacciones.ComisionImpuesto ORDER BY IdComision, VigenciaDesde;
