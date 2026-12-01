-- Run in the matching isolated QA database. Replace all placeholders.
SET NOCOUNT ON;
DECLARE @cuenta int = 0, @cliente int = 0, @solicitud bigint = 0;
SELECT IdCuenta, NumeroCuenta, IdAgencia, IdProducto, IdSubProducto, Estado, Saldo, SaldoRetenido
FROM Cuentas.Cuenta WHERE IdCuenta=@cuenta;
SELECT Rol, FechaInicio, FechaFin, RevocadoEn
FROM Cuentas.CuentaAutorizado WHERE IdCuenta=@cuenta AND Rol='Tutor';
SELECT Evento, IdCliente, FechaHito, FechaRegistro
FROM Clientes.SeguimientoTarea
WHERE IdCliente=@cliente AND Evento='CLI_MAYORIA_EDAD';
SELECT a.IdAsientoContable, a.Estado, a.IdFechaContable,
       m.IdCuentaContable, m.TipoMovimiento, m.Monto
FROM Contabilidad.AsientoContable AS a
JOIN Contabilidad.MovimientosContables AS m ON m.IdAsientoContable=a.IdAsientoContable
WHERE a.ClaveEventoContable=CONCAT('CTA-SUBPRODUCTO:',@solicitud)
ORDER BY m.TipoMovimiento;
SELECT TipoEvento, EstadoAnterior, EstadoActual, RealizadoPor, IdAgencia
FROM Cuentas.CuentaEvento
WHERE IdCuenta=@cuenta AND TipoEvento='CambioSubproducto';

-- List eligible CAPITAL assignments in resolver priority order. Confirm the effective
-- assignment for each side with QA Accounting if more than one class/candidate matches.
DECLARE @origen int = 0, @destino int = 0, @fechaContable date = NULL;
SELECT s.IdSubProducto, k.IdClase, v.IdCuentaContable, c.CodigoCuenta,
       CASE WHEN v.IdSubProducto=s.IdSubProducto THEN 'SUBPRODUCTO'
            WHEN v.IdProducto=p.IdProducto THEN 'PRODUCTO' ELSE 'TIPO' END AS Nivel,
       v.VigenciaDesde, v.VigenciaHasta
FROM ProductosFinancieros.SubProducto AS s
JOIN ProductosFinancieros.Producto AS p ON p.IdProducto=s.IdProducto
JOIN Contabilidad.ClaseCuentaProducto AS k ON k.IdTipoProducto=p.IdTipoProducto
JOIN Contabilidad.CuentaProducto AS v ON v.IdClase=k.IdClase
JOIN Contabilidad.CuentasContables AS c ON c.IdCuentaContable=v.IdCuentaContable
WHERE s.IdSubProducto IN (@origen,@destino)
  AND k.Estado='A' AND k.CodigoRol='CAPITAL'
  AND k.Situacion IS NULL AND k.Condicion IS NULL AND k.Tramo IS NULL
  AND v.Estado='A' AND v.VigenciaDesde<=@fechaContable
  AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta>=@fechaContable)
  AND (v.IdSubProducto=s.IdSubProducto OR v.IdProducto=p.IdProducto
       OR (v.IdProducto IS NULL AND v.IdSubProducto IS NULL))
ORDER BY s.IdSubProducto,k.IdClase,
         CASE WHEN v.IdSubProducto=s.IdSubProducto THEN 1
              WHEN v.IdProducto=p.IdProducto THEN 2 ELSE 3 END,
         v.VigenciaDesde DESC;
