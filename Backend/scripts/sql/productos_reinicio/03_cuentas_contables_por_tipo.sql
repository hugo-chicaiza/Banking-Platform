/* Reinicio del catálogo de productos (2026-11-29) · CooperativaDB · cuentas por tipo.

   Correr DESPUÉS de la migración 202611291000_productos_grupos (y del borrado, si se hizo).
   Asigna, a nivel de tipo (sin producto ni modelo), la cuenta contable de cada rol que aún
   no tiene una: los segmentos de crédito nuevos (inmobiliario, vivienda de interés social y
   público, productivo) y el depósito a plazo. Las de ahorro, corriente, consumo,
   microcrédito y tarjeta ya existen y se reutilizan.

   Solo usa la cuenta base del rol cuando es una cuenta activa, imputable y de último nivel
   del catálogo SEPS. El capital (nivel PRODUCTO) NO se asigna aquí: se elige por cada
   subproducto en Contabilidad → Cuentas por producto.

   Por defecto es un ENSAYO; cambie @confirmar a 1 para guardar. */
SET XACT_ABORT ON;
SET NOCOUNT ON;

DECLARE @confirmar bit = 0;
DECLARE @hoy date = CONVERT(date, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');

IF COL_LENGTH('Contabilidad.ClaseCuentaProducto', 'SegmentoCredito') IS NULL
    THROW 57533, 'Aplique primero la migración 202611291000_productos_grupos.', 1;

BEGIN TRANSACTION;

DECLARE @nuevas TABLE (IdClase int, Tipo varchar(25), Segmento varchar(15), Rol varchar(30), Cuenta varchar(30), Nombre varchar(200));

INSERT Contabilidad.CuentaProducto (IdClase, IdProducto, IdSubProducto, IdCuentaContable, VigenciaDesde, Estado)
OUTPUT inserted.IdClase, NULL, NULL, NULL, NULL, NULL INTO @nuevas (IdClase, Tipo, Segmento, Rol, Cuenta, Nombre)
SELECT k.IdClase, NULL, NULL, c.IdCuentaContable, @hoy, 'A'
FROM Contabilidad.ClaseCuentaProducto k
JOIN Contabilidad.CuentasContables c ON c.CodigoCuenta = k.CuentaBase
WHERE k.Estado = 'A' AND k.Nivel = 'TIPO'
  AND c.Estado = 1 AND c.EsImputable = 1
  AND NOT EXISTS (SELECT 1 FROM Contabilidad.CuentasContables h WHERE h.IdCuentaSuperior = c.IdCuentaContable)
  AND NOT EXISTS (SELECT 1 FROM Contabilidad.CuentaProducto v
                  WHERE v.IdClase = k.IdClase AND v.IdProducto IS NULL AND v.IdSubProducto IS NULL AND v.Estado = 'A');

UPDATE n SET Tipo = t.Codigo, Segmento = k.SegmentoCredito, Rol = k.CodigoRol, Cuenta = c.CodigoCuenta, Nombre = c.NombreCuenta
FROM @nuevas n
JOIN Contabilidad.ClaseCuentaProducto k ON k.IdClase = n.IdClase
JOIN ProductosFinancieros.TipoProducto t ON t.IdTipoProducto = k.IdTipoProducto
JOIN Contabilidad.CuentasContables c ON c.CodigoCuenta = k.CuentaBase;

SELECT Tipo, Segmento, Rol, Cuenta, Nombre FROM @nuevas ORDER BY Tipo, Segmento, Rol, Cuenta;

-- Roles de tipo que siguen sin cuenta (la base no es una cuenta de último nivel): asignar a mano
SELECT t.Codigo AS Tipo, k.SegmentoCredito AS Segmento, k.CodigoRol AS Rol, k.CuentaBase AS Base
FROM Contabilidad.ClaseCuentaProducto k
JOIN ProductosFinancieros.TipoProducto t ON t.IdTipoProducto = k.IdTipoProducto
WHERE k.Estado = 'A' AND k.Nivel = 'TIPO'
  AND NOT EXISTS (SELECT 1 FROM Contabilidad.CuentaProducto v
                  WHERE v.IdClase = k.IdClase AND v.IdProducto IS NULL AND v.IdSubProducto IS NULL AND v.Estado = 'A')
ORDER BY t.Codigo, k.SegmentoCredito, k.Orden;

IF @confirmar = 1
BEGIN
    COMMIT TRANSACTION;
    PRINT 'Asignaciones guardadas.';
END
ELSE
BEGIN
    ROLLBACK TRANSACTION;
    PRINT 'Ensayo: no se guardó nada (cambie @confirmar a 1 para guardar).';
END;
