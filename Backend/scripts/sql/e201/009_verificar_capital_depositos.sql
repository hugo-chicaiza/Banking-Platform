/* CooperativaDB. Solo lectura. Ejecutar antes y después de los dos up de E2-01. */
IF DB_NAME() <> N'CooperativaDB'
    THROW 57897, N'Seleccione CooperativaDB para verificar E2-01.', 1;

SELECT cuenta.IdCuentaContable, cuenta.CodigoCuenta, padre.CodigoCuenta AS CuentaPadre,
       cuenta.Estado, cuenta.EsImputable, cuenta.SoloAutomatica, cuenta.Saldo,
       (SELECT COUNT_BIG(*) FROM Contabilidad.MovimientosContables AS m
        WHERE m.IdCuentaContable = cuenta.IdCuentaContable) AS CantidadLineas
FROM Contabilidad.CuentasContables AS cuenta
LEFT JOIN Contabilidad.CuentasContables AS padre ON padre.IdCuentaContable = cuenta.IdCuentaSuperior
WHERE cuenta.CodigoCuenta = '21011005';

SELECT tipo.Codigo AS TipoProducto, clase.CuentaBase, cuenta.CodigoCuenta, cuenta.SoloAutomatica
FROM Contabilidad.CuentasContables AS cuenta
JOIN Contabilidad.ClaseCuentaProducto AS clase ON cuenta.CodigoCuenta LIKE clase.CuentaBase + '%'
JOIN ProductosFinancieros.TipoProducto AS tipo ON tipo.IdTipoProducto = clase.IdTipoProducto
WHERE clase.Estado = 'A' AND clase.CodigoRol = 'CAPITAL'
  AND tipo.Codigo IN ('CUENTA_AHORRO', 'CUENTA_CORRIENTE')
  AND cuenta.Estado = 1 AND cuenta.EsImputable = 1 AND cuenta.SoloAutomatica = 0
ORDER BY tipo.Codigo, cuenta.CodigoCuenta;

SELECT OBJECT_NAME(parent_id) AS Tabla, name AS Disparador, is_disabled
FROM sys.triggers
WHERE object_id IN (
    OBJECT_ID(N'Contabilidad.trg_CuentasContables_CapitalDepositos', N'TR'),
    OBJECT_ID(N'Contabilidad.trg_CuentaProducto_CapitalDepositos', N'TR')
)
ORDER BY Tabla;
