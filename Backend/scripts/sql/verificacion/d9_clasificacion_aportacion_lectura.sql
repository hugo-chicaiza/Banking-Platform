/* Diagnóstico de solo lectura · CooperativaDB asociada a backend-dev2.
   Compare el servidor devuelto con la configuración de la aplicación. */
SET NOCOUNT ON;
SELECT @@SERVERNAME AS Servidor, DB_NAME() AS Base, SYSUTCDATETIME() AS ObservadoUtc;
IF DB_NAME() <> N'CooperativaDB'
    THROW 57810, N'Abra CooperativaDB de backend-dev2 antes de ejecutar este diagnóstico.', 1;

SELECT OBJECT_SCHEMA_NAME(c.object_id) AS Esquema, OBJECT_NAME(c.object_id) AS Objeto,
       c.name AS Columna, TYPE_NAME(c.user_type_id) AS Tipo, c.max_length, c.is_nullable
FROM sys.columns c
WHERE c.object_id IN (OBJECT_ID(N'Cuentas.Cuenta'), OBJECT_ID(N'ProductosFinancieros.Producto'),
      OBJECT_ID(N'ProductosFinancieros.SubProducto'), OBJECT_ID(N'ProductosFinancieros.TipoProducto'))
  AND c.name IN (N'IdCuenta',N'IdProducto',N'IdSubProducto',N'IdTipoProducto',N'TipoProducto',N'TipoCuenta',N'Codigo')
ORDER BY Esquema,Objeto,c.column_id;

SELECT OBJECT_NAME(f.parent_object_id) AS Objeto,f.name AS Restriccion,
       f.is_disabled,f.is_not_trusted,f.definition
FROM sys.check_constraints f
WHERE f.parent_object_id=OBJECT_ID(N'ProductosFinancieros.Producto')
  AND f.name IN (N'CK_Producto_Tipo',N'CK_Producto_TipoCuenta');

SELECT f.name AS Clave,OBJECT_NAME(f.parent_object_id) AS Objeto,
       COL_NAME(k.parent_object_id,k.parent_column_id) AS Columna,
       OBJECT_NAME(f.referenced_object_id) AS Destino,
       COL_NAME(k.referenced_object_id,k.referenced_column_id) AS ColumnaDestino,
       f.is_disabled,f.is_not_trusted
FROM sys.foreign_keys f JOIN sys.foreign_key_columns k ON k.constraint_object_id=f.object_id
WHERE f.parent_object_id IN (OBJECT_ID(N'Cuentas.Cuenta'),OBJECT_ID(N'ProductosFinancieros.Producto'),
      OBJECT_ID(N'ProductosFinancieros.SubProducto'))
  AND f.referenced_object_id IN (OBJECT_ID(N'ProductosFinancieros.Producto'),
      OBJECT_ID(N'ProductosFinancieros.SubProducto'),OBJECT_ID(N'ProductosFinancieros.TipoProducto'))
ORDER BY f.name,k.constraint_column_id;

SELECT Codigo,IdTipoProducto,Estado,GeneraNumeroCuenta
FROM ProductosFinancieros.TipoProducto WHERE Codigo='CERTIFICADO_APORTACION';

-- La ventana de publicación requiere cero productos incompatibles y cero pares de cuenta incoherentes.
SELECT p.TipoProducto,p.TipoCuenta,t.Codigo AS CodigoTipoProducto,COUNT_BIG(*) AS Productos,
       CASE
           WHEN p.TipoProducto IS NULL THEN 'REVISAR_CLASIFICACION'
           WHEN t.Codigo='CERTIFICADO_APORTACION' AND p.TipoProducto='Cuenta' AND p.TipoCuenta IS NULL THEN 'OK'
           WHEN t.Codigo='CERTIFICADO_APORTACION' THEN 'REVISAR_CERTIFICADO'
           WHEN p.TipoProducto='Cuenta' AND t.IdTipoProducto IS NOT NULL
                AND p.TipoCuenta IN ('Ahorro','Corriente') THEN 'OK'
           WHEN p.TipoProducto='Cuenta' OR p.TipoCuenta IS NOT NULL THEN 'REVISAR_CLASIFICACION'
           ELSE 'OK'
       END AS Resultado
FROM ProductosFinancieros.Producto p
LEFT JOIN ProductosFinancieros.TipoProducto t ON t.IdTipoProducto=p.IdTipoProducto
GROUP BY p.TipoProducto,p.TipoCuenta,t.Codigo,t.IdTipoProducto
ORDER BY Resultado,p.TipoProducto,p.TipoCuenta;

SELECT COUNT_BIG(*) AS CuentasConProductoYSubproductoIncoherentes
FROM Cuentas.Cuenta c LEFT JOIN ProductosFinancieros.SubProducto s
  ON s.IdSubProducto=c.IdSubProducto AND s.IdProducto=c.IdProducto
WHERE s.IdSubProducto IS NULL;

-- Localice consumidores SQL adicionales. El resultado no incluye definiciones ni datos del cliente.
SELECT OBJECT_SCHEMA_NAME(o.object_id) AS Esquema,o.name AS Objeto,o.type_desc
FROM sys.objects o JOIN sys.sql_modules m ON m.object_id=o.object_id
WHERE (m.definition LIKE '%TipoCuenta%' OR m.definition LIKE '%IdTipoProducto%')
  AND (m.definition LIKE '%Producto%' OR m.definition LIKE '%Cuenta%')
ORDER BY Esquema,Objeto;

SELECT OBJECT_SCHEMA_NAME(t.parent_id) AS Esquema,OBJECT_NAME(t.parent_id) AS Tabla,
       t.name AS Disparador,t.is_disabled
FROM sys.triggers t
WHERE t.parent_id IN (OBJECT_ID(N'ProductosFinancieros.Producto'),
      OBJECT_ID(N'ProductosFinancieros.TipoProducto'),OBJECT_ID(N'Cuentas.Cuenta'))
ORDER BY Esquema,Tabla,Disparador;
