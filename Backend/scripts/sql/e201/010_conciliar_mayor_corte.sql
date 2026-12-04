/* CooperativaDB · comparación de solo lectura para el traslado a E4-08. */
SET NOCOUNT ON;

SELECT c.CodigoCuenta, a.Estado, t.Codigo AS TipoAsiento,
       COUNT_BIG(*) AS Lineas,
       SUM(CASE WHEN m.TipoMovimiento = 'DEBITO' THEN m.Monto ELSE 0 END) AS Debe,
       SUM(CASE WHEN m.TipoMovimiento = 'CREDITO' THEN m.Monto ELSE 0 END) AS Haber
FROM Contabilidad.CuentasContables AS c
JOIN Contabilidad.MovimientosContables AS m ON m.IdCuentaContable = c.IdCuentaContable
LEFT JOIN Contabilidad.AsientoContable AS a ON a.IdAsientoContable = m.IdAsientoContable
LEFT JOIN Contabilidad.TiposAsiento AS t ON t.IdTipoAsiento = a.IdTipoAsiento
WHERE c.CodigoCuenta IN ('110105','210135')
GROUP BY c.CodigoCuenta, a.Estado, t.Codigo
ORDER BY c.CodigoCuenta, a.Estado, t.Codigo;

SELECT a.NumeroAsiento, r.Estado, r.FechaEjecucion, c.CodigoCuenta,
       l.TipoMovimiento, l.Monto AS MontoAutorizado,
       SUM(CASE WHEN m.IdMovimientoContable IS NULL THEN 0 ELSE m.Monto END) AS MontoContabilizado
FROM E201.Reclasificacion AS r
JOIN E201.LineaReclasificacion AS l ON l.IdSolicitud = r.IdSolicitud
JOIN Contabilidad.AsientoContable AS a ON a.IdAsientoContable = r.IdAsientoContable
JOIN Contabilidad.CuentasContables AS c ON c.IdCuentaContable = l.IdCuentaContable
LEFT JOIN Contabilidad.MovimientosContables AS m ON m.IdAsientoContable = r.IdAsientoContable
    AND m.IdCuentaContable = l.IdCuentaContable AND m.TipoMovimiento = l.TipoMovimiento
WHERE r.Estado = 'EJECUTADA'
GROUP BY r.IdSolicitud, a.NumeroAsiento, r.Estado, r.FechaEjecucion, c.CodigoCuenta, l.TipoMovimiento, l.Monto
HAVING EXISTS (
    SELECT 1
    FROM E201.LineaReclasificacion AS origen
    JOIN Contabilidad.CuentasContables AS cuenta ON cuenta.IdCuentaContable = origen.IdCuentaContable
    WHERE origen.IdSolicitud = r.IdSolicitud AND cuenta.CodigoCuenta IN ('110105','210135')
)
ORDER BY r.FechaEjecucion, c.CodigoCuenta;
