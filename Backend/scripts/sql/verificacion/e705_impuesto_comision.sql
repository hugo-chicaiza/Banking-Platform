/* CooperativaDB · solo lectura. Antes y después de 202612081800_e705_impuesto_comision. */
SELECT CASE x.Piezas WHEN 7 THEN 'OK' WHEN 0 THEN 'SIN APLICAR' ELSE 'REVISAR' END AS Migracion
FROM (SELECT
    CASE WHEN OBJECT_ID(N'Transacciones.ComisionImpuesto', N'U') IS NULL THEN 0 ELSE 1 END
  + CASE WHEN EXISTS (SELECT 1 FROM sys.triggers WHERE is_disabled = 0
        AND object_id = OBJECT_ID(N'Transacciones.trg_ComisionImpuesto_Versiones')) THEN 1 ELSE 0 END
  + CASE WHEN OBJECT_ID(N'Transacciones.FK_TransaccionComision_Impuesto', N'F') IS NULL THEN 0 ELSE 1 END
  + CASE WHEN OBJECT_ID(N'Transacciones.CK_TransaccionComision_Impuesto', N'C') IS NULL THEN 0 ELSE 1 END
  + CASE WHEN COL_LENGTH(N'Transacciones.TransaccionComision', N'MontoImpuesto') IS NULL THEN 0 ELSE 1 END
  + (SELECT COUNT(*) FROM Parametros.Parametro WHERE Estado = 'A' AND EsSensible = 1
        AND Clave IN ('FUNCION_COMISION_IMPUESTO', 'TRX_IMPUESTO_COMISION_PORCENTAJE')) AS Piezas) x;

-- Recién aplicada: solo FUNCION_COMISION_IMPUESTO = 'false'.
SELECT p.Clave, v.Valor, v.VigenciaDesde, v.VigenciaHasta
FROM Parametros.Parametro p
LEFT JOIN Parametros.ParametroValor v ON v.IdParametro = p.IdParametro AND v.Estado = 'A'
WHERE p.Clave IN ('FUNCION_COMISION_IMPUESTO', 'TRX_IMPUESTO_COMISION_PORCENTAJE');

-- Plantilla de la comisión: para activar debe tener IMPUESTO al débito y al crédito.
SELECT p.Version, p.VigenciaDesde, d.Orden, d.TipoMovimiento, d.ComponenteImporte, d.OrigenCuenta, c.CodigoCuenta
FROM Contabilidad.PlantillaAsiento p
JOIN Contabilidad.PlantillaAsientoDetalle d ON d.IdPlantillaAsiento = p.IdPlantillaAsiento
LEFT JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = d.IdCuentaContable
WHERE p.CodigoPlantilla = 'CUENTAS_COMISION' AND p.Estado = 1
ORDER BY p.Version, d.Orden;
