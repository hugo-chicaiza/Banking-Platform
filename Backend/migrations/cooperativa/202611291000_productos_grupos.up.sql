/* Rediseño del catálogo de productos (2026-11-29).

   Jerarquía: Producto (GrupoProducto: Cuentas, Tarjetas, Créditos, Inversiones) →
   Subproducto (Producto: Ahorros, Corriente, Débito, Hipotecarios…) → Modelo comercial
   (SubProducto: CDA, TVDB, CRHP…). Las cuentas contables se definen hasta el subproducto.

   1. ProductosFinancieros.GrupoProducto y Producto.IdGrupoProducto.
   2. Producto.TipoTarjeta (Debito/Credito): deja de depender del prefijo TDB/TCR del código.
   3. Producto 'Inversion' y su clase contable DEPOSITO_PLAZO (2103).
   4. Un subproducto de crédito ES su tipo de crédito (1:1). TipoCredito.Segmento fija la
      cartera SEPS; las clases contables de crédito pasan a ser por segmento.
   5. Comisiones y seguros pertenecen a un grupo; las comisiones son COMISION o RECARGO.
      En crédito solo se vinculan recargos (Res. 165-2015-F art. 12).
   6. Tasas de inversión (TipoTasa INVERSION). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57520, 'Falta confirmar la base destino (grupos de productos).', 1;

BEGIN TRANSACTION;
SET NOCOUNT ON;

/* 1. Grupos de productos */
IF OBJECT_ID('ProductosFinancieros.GrupoProducto') IS NULL
    CREATE TABLE ProductosFinancieros.GrupoProducto (
        IdGrupoProducto int IDENTITY(1, 1) NOT NULL CONSTRAINT PK_GrupoProducto PRIMARY KEY,
        Codigo varchar(10) NOT NULL CONSTRAINT UQ_GrupoProducto_Codigo UNIQUE,
        Nombre varchar(60) NOT NULL,
        Naturaleza varchar(10) NOT NULL
            CONSTRAINT CK_GrupoProducto_Naturaleza CHECK (Naturaleza IN ('Cuenta', 'Tarjeta', 'Credito', 'Inversion')),
        Descripcion varchar(250) NULL,
        Orden smallint NOT NULL CONSTRAINT DF_GrupoProducto_Orden DEFAULT (100),
        Estado char(1) NOT NULL CONSTRAINT DF_GrupoProducto_Estado DEFAULT ('A')
            CONSTRAINT CK_GrupoProducto_Estado CHECK (Estado IN ('A', 'I')),
        FechaRegistro datetime2 NOT NULL CONSTRAINT DF_GrupoProducto_Fecha DEFAULT (SYSUTCDATETIME())
    );

IF COL_LENGTH('ProductosFinancieros.Producto', 'IdGrupoProducto') IS NULL
    ALTER TABLE ProductosFinancieros.Producto ADD IdGrupoProducto int NULL
        CONSTRAINT FK_Producto_GrupoProducto REFERENCES ProductosFinancieros.GrupoProducto (IdGrupoProducto);
IF COL_LENGTH('ProductosFinancieros.Producto', 'TipoTarjeta') IS NULL
    ALTER TABLE ProductosFinancieros.Producto ADD TipoTarjeta varchar(7) NULL
        CONSTRAINT CK_Producto_TipoTarjeta CHECK (TipoTarjeta IS NULL OR TipoTarjeta IN ('Debito', 'Credito'));

IF COL_LENGTH('Credito.TipoCredito', 'Segmento') IS NULL
    ALTER TABLE Credito.TipoCredito ADD Segmento varchar(15) NOT NULL
        CONSTRAINT DF_TipoCredito_Segmento DEFAULT ('CONSUMO')
        CONSTRAINT CK_TipoCredito_Segmento CHECK (Segmento IN ('CONSUMO', 'MICROCREDITO', 'INMOBILIARIO', 'VIVIENDA_IP', 'PRODUCTIVO'));

IF COL_LENGTH('Contabilidad.ClaseCuentaProducto', 'SegmentoCredito') IS NULL
    ALTER TABLE Contabilidad.ClaseCuentaProducto ADD SegmentoCredito varchar(15) NULL
        CONSTRAINT CK_ClaseCuentaProducto_Segmento CHECK (SegmentoCredito IS NULL OR SegmentoCredito IN ('CONSUMO', 'MICROCREDITO', 'INMOBILIARIO', 'VIVIENDA_IP', 'PRODUCTIVO'));

IF COL_LENGTH('Transacciones.Comisiones', 'Naturaleza') IS NULL
    ALTER TABLE Transacciones.Comisiones ADD Naturaleza varchar(8) NOT NULL
        CONSTRAINT DF_Comisiones_Naturaleza DEFAULT ('COMISION')
        CONSTRAINT CK_Comisiones_Naturaleza CHECK (Naturaleza IN ('COMISION', 'RECARGO'));
IF COL_LENGTH('Transacciones.Comisiones', 'IdGrupoProducto') IS NULL
    ALTER TABLE Transacciones.Comisiones ADD IdGrupoProducto int NULL
        CONSTRAINT FK_Comisiones_GrupoProducto REFERENCES ProductosFinancieros.GrupoProducto (IdGrupoProducto);
IF COL_LENGTH('Credito.Seguro', 'IdGrupoProducto') IS NULL
    ALTER TABLE Credito.Seguro ADD IdGrupoProducto int NULL
        CONSTRAINT FK_Seguro_GrupoProducto REFERENCES ProductosFinancieros.GrupoProducto (IdGrupoProducto);
GO

/* Datos de los grupos y de las columnas nuevas */
SET NOCOUNT ON;
MERGE ProductosFinancieros.GrupoProducto AS d
USING (VALUES ('CTA', 'Cuentas', 'Cuenta', 'Cuentas de ahorro y corrientes.', 10),
              ('TAR', 'Tarjetas', 'Tarjeta', 'Tarjetas de débito y de crédito.', 20),
              ('CRE', 'Créditos', 'Credito', 'Créditos hipotecarios, de consumo y otros.', 30),
              ('INV', 'Inversiones', 'Inversion', 'Depósitos a plazo fijo.', 40))
    AS o (Codigo, Nombre, Naturaleza, Descripcion, Orden)
   ON d.Codigo = o.Codigo
WHEN NOT MATCHED THEN INSERT (Codigo, Nombre, Naturaleza, Descripcion, Orden)
    VALUES (o.Codigo, o.Nombre, o.Naturaleza, o.Descripcion, o.Orden);

UPDATE p SET IdGrupoProducto = g.IdGrupoProducto
FROM ProductosFinancieros.Producto p
JOIN ProductosFinancieros.GrupoProducto g
  ON g.Codigo = CASE p.TipoProducto WHEN 'Cuenta' THEN 'CTA' WHEN 'Tarjeta' THEN 'TAR' WHEN 'Credito' THEN 'CRE' END
WHERE p.IdGrupoProducto IS NULL;

-- Un producto de tarjeta con un solo tipo de subproducto toma ese tipo
UPDATE p SET TipoTarjeta = x.Tipo
FROM ProductosFinancieros.Producto p
CROSS APPLY (SELECT MIN(CASE LEFT(s.CodigoSubProducto, 3) WHEN 'TDB' THEN 'Debito' WHEN 'TCR' THEN 'Credito' END) AS Tipo,
                    COUNT(DISTINCT LEFT(s.CodigoSubProducto, 3)) AS Tipos
             FROM ProductosFinancieros.SubProducto s WHERE s.IdProducto = p.IdProducto) x
WHERE p.TipoProducto = 'Tarjeta' AND p.TipoTarjeta IS NULL AND x.Tipos = 1;

UPDATE Credito.TipoCredito SET Segmento = 'MICROCREDITO' WHERE CodigoTipoCredito = 'MICRO';

UPDATE k SET SegmentoCredito = tc.Segmento
FROM Contabilidad.ClaseCuentaProducto k
JOIN Credito.TipoCredito tc ON tc.IdTipoCredito = k.IdTipoCredito
WHERE k.SegmentoCredito IS NULL;

UPDATE c SET IdGrupoProducto = g.IdGrupoProducto
FROM Transacciones.Comisiones c
JOIN ProductosFinancieros.GrupoProducto g ON g.Codigo = 'TAR'
WHERE c.IdGrupoProducto IS NULL AND c.TipoComision IN ('Emision Tarjeta', 'Reposicion Tarjeta');

UPDATE s SET IdGrupoProducto = g.IdGrupoProducto
FROM Credito.Seguro s
JOIN ProductosFinancieros.GrupoProducto g ON g.Codigo = 'CRE'
WHERE s.IdGrupoProducto IS NULL;
GO

/* 3. Producto Inversion, tipo contable DEPOSITO_PLAZO y tasas de inversión */
SET NOCOUNT ON;
ALTER TABLE ProductosFinancieros.Producto DROP CONSTRAINT CK_Producto_Tipo;
ALTER TABLE ProductosFinancieros.Producto ADD CONSTRAINT CK_Producto_Tipo
    CHECK (TipoProducto IN ('Cuenta', 'Tarjeta', 'Credito', 'Inversion'));

IF NOT EXISTS (SELECT 1 FROM ProductosFinancieros.TipoProducto WHERE Codigo = 'DEPOSITO_PLAZO')
    INSERT ProductosFinancieros.TipoProducto (IdTipoProducto, Codigo, Nombre, SubcuentaCatalogo, GeneraNumeroCuenta)
    SELECT ISNULL(MAX(IdTipoProducto), 0) + 1, 'DEPOSITO_PLAZO', 'Depósito a plazo', '2103', 1
    FROM ProductosFinancieros.TipoProducto;

ALTER TABLE Credito.TasaInteres DROP CONSTRAINT CK_TasaInteres_TipoTasa;
ALTER TABLE Credito.TasaInteres ADD CONSTRAINT CK_TasaInteres_TipoTasa
    CHECK (TipoTasa IN ('CREDITO', 'AHORRO', 'INVERSION', 'TARJETA_COMPRA', 'TARJETA_AVANCE',
                        'TARJETA_DIFERIDO', 'TARJETA_EXTERIOR', 'TARJETA_MORA'));

ALTER TABLE Transacciones.Comisiones DROP CONSTRAINT CK_Comisiones_Tipo;
ALTER TABLE Transacciones.Comisiones ADD CONSTRAINT CK_Comisiones_Tipo
    CHECK (TipoComision IN ('Retiro', 'Transferencia', 'Consulta', 'Mantenimiento', 'Emision Tarjeta',
                            'Reposicion Tarjeta', 'Chequera', 'Certificado', 'Cheque Protestado',
                            'Gastos Cobranza', 'Precancelacion', 'Otro'));

-- 4. Un tipo de crédito pertenece a un solo subproducto
IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_Producto_TipoCredito' AND object_id = OBJECT_ID('ProductosFinancieros.Producto'))
    DROP INDEX IX_Producto_TipoCredito ON ProductosFinancieros.Producto;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_Producto_TipoCredito' AND object_id = OBJECT_ID('ProductosFinancieros.Producto'))
    CREATE UNIQUE INDEX UX_Producto_TipoCredito ON ProductosFinancieros.Producto (IdTipoCredito)
        WHERE IdTipoCredito IS NOT NULL;

-- Las clases de crédito se identifican por segmento, no por tipo de crédito
IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_ClaseCuentaProducto' AND object_id = OBJECT_ID('Contabilidad.ClaseCuentaProducto'))
    DROP INDEX UX_ClaseCuentaProducto ON Contabilidad.ClaseCuentaProducto;
UPDATE Contabilidad.ClaseCuentaProducto SET IdTipoCredito = NULL WHERE SegmentoCredito IS NOT NULL;
CREATE UNIQUE INDEX UX_ClaseCuentaProducto ON Contabilidad.ClaseCuentaProducto
    (IdTipoProducto, SegmentoCredito, CodigoRol, Situacion, Condicion, Tramo);
GO

/* Clases contables de los segmentos que faltan (copiadas de CONSUMO con su rama SEPS) y del
   depósito a plazo. Todas las cuentas base existen en el catálogo único de cuentas. */
SET NOCOUNT ON;
DECLARE @credito int = (SELECT IdTipoProducto FROM ProductosFinancieros.TipoProducto WHERE Codigo = 'CREDITO');
DECLARE @plazo int = (SELECT IdTipoProducto FROM ProductosFinancieros.TipoProducto WHERE Codigo = 'DEPOSITO_PLAZO');
DECLARE @ahorro int = (SELECT IdTipoProducto FROM ProductosFinancieros.TipoProducto WHERE Codigo = 'CUENTA_AHORRO');
DECLARE @mapa TABLE (Segmento varchar(15), Consumo varchar(6), Nueva varchar(6));
INSERT @mapa VALUES
 -- prefijos de cartera (4 dígitos; el tramo se conserva)
 ('INMOBILIARIO','1402','1403'),('INMOBILIARIO','1410','1411'),('INMOBILIARIO','1418','1419'),
 ('INMOBILIARIO','1426','1427'),('INMOBILIARIO','1434','1435'),('INMOBILIARIO','1442','1443'),
 ('INMOBILIARIO','1450','1451'),('INMOBILIARIO','1458','1459'),('INMOBILIARIO','1466','1467'),
 ('PRODUCTIVO','1402','1401'),('PRODUCTIVO','1410','1409'),('PRODUCTIVO','1418','1417'),
 ('PRODUCTIVO','1426','1425'),('PRODUCTIVO','1434','1433'),('PRODUCTIVO','1442','1441'),
 ('PRODUCTIVO','1450','1449'),('PRODUCTIVO','1458','1457'),('PRODUCTIVO','1466','1465'),
 ('VIVIENDA_IP','1402','1408'),('VIVIENDA_IP','1410','1416'),('VIVIENDA_IP','1418','1424'),
 ('VIVIENDA_IP','1426','1432'),('VIVIENDA_IP','1434','1440'),('VIVIENDA_IP','1442','1448'),
 ('VIVIENDA_IP','1450','1456'),('VIVIENDA_IP','1458','1464'),('VIVIENDA_IP','1466','1472'),
 -- cuentas completas por segmento
 ('INMOBILIARIO','160310','160315'),('INMOBILIARIO','510410','510415'),('INMOBILIARIO','149910','149915'),
 ('INMOBILIARIO','440220','440230'),('INMOBILIARIO','710910','710915'),('INMOBILIARIO','640410','640415'),
 ('PRODUCTIVO','160310','160305'),('PRODUCTIVO','510410','510405'),('PRODUCTIVO','149910','149905'),
 ('PRODUCTIVO','440220','440210'),('PRODUCTIVO','710910','710905'),('PRODUCTIVO','640410','640405'),
 ('VIVIENDA_IP','160310','160340'),('VIVIENDA_IP','510410','510427'),('VIVIENDA_IP','149910','149940'),
 ('VIVIENDA_IP','440220','440235'),('VIVIENDA_IP','710910','710940'),('VIVIENDA_IP','640410','640440');

INSERT Contabilidad.ClaseCuentaProducto (IdTipoProducto, IdTipoCredito, SegmentoCredito, CodigoRol,
    Situacion, Condicion, Tramo, CuentaBase, Nivel, Obligatorio, SoloConTasa, Orden, Estado)
SELECT k.IdTipoProducto, NULL, s.Segmento,
       k.CodigoRol, k.Situacion, k.Condicion, k.Tramo,
       COALESCE(completa.Nueva, prefijo.Nueva + SUBSTRING(k.CuentaBase, 5, 30), k.CuentaBase),
       k.Nivel, k.Obligatorio, k.SoloConTasa, k.Orden, k.Estado
FROM Contabilidad.ClaseCuentaProducto k
CROSS JOIN (VALUES ('INMOBILIARIO'), ('PRODUCTIVO'), ('VIVIENDA_IP')) s (Segmento)
OUTER APPLY (SELECT m.Nueva FROM @mapa m WHERE m.Segmento = s.Segmento AND m.Consumo = k.CuentaBase) completa
OUTER APPLY (SELECT m.Nueva FROM @mapa m WHERE m.Segmento = s.Segmento AND LEN(m.Consumo) = 4
                AND LEN(k.CuentaBase) > 4 AND m.Consumo = LEFT(k.CuentaBase, 4)) prefijo
WHERE k.IdTipoProducto = @credito AND k.SegmentoCredito = 'CONSUMO' AND k.Estado = 'A'
  AND NOT EXISTS (SELECT 1 FROM Contabilidad.ClaseCuentaProducto x
                  WHERE x.IdTipoProducto = k.IdTipoProducto AND x.SegmentoCredito = s.Segmento
                    AND x.CodigoRol = k.CodigoRol AND ISNULL(x.Situacion, '') = ISNULL(k.Situacion, '')
                    AND ISNULL(x.Condicion, '') = ISNULL(k.Condicion, '') AND ISNULL(x.Tramo, 0) = ISNULL(k.Tramo, 0));

INSERT Contabilidad.ClaseCuentaProducto (IdTipoProducto, IdTipoCredito, SegmentoCredito, CodigoRol,
    Situacion, Condicion, Tramo, CuentaBase, Nivel, Obligatorio, SoloConTasa, Orden, Estado)
SELECT @plazo, NULL, NULL, v.Rol, NULL, NULL, NULL, v.Base,
       v.Nivel, 1, v.ConTasa, v.Orden, 'A'
FROM (VALUES ('CAPITAL', '2103', 'PRODUCTO', 0, 10),
             ('INTERES_GASTO', '410130', 'TIPO', 1, 30),
             ('INTERES_POR_PAGAR', '250115', 'TIPO', 1, 40)) v (Rol, Base, Nivel, ConTasa, Orden)
WHERE NOT EXISTS (SELECT 1 FROM Contabilidad.ClaseCuentaProducto x WHERE x.IdTipoProducto = @plazo AND x.CodigoRol = v.Rol);

-- Depósitos no cubiertos: las mismas cuentas que el ahorro
INSERT Contabilidad.ClaseCuentaProducto (IdTipoProducto, IdTipoCredito, SegmentoCredito, CodigoRol,
    Situacion, Condicion, Tramo, CuentaBase, Nivel, Obligatorio, SoloConTasa, Orden, Estado)
SELECT @plazo, NULL, NULL, k.CodigoRol, NULL, NULL, NULL,
       k.CuentaBase, k.Nivel, k.Obligatorio, k.SoloConTasa, k.Orden, 'A'
FROM Contabilidad.ClaseCuentaProducto k
WHERE k.IdTipoProducto = @ahorro AND k.CodigoRol IN ('DEPOSITO_NO_CUBIERTO', 'CONTRA_DEPOSITO_NO_CUBIERTO')
  AND NOT EXISTS (SELECT 1 FROM Contabilidad.ClaseCuentaProducto x WHERE x.IdTipoProducto = @plazo AND x.CodigoRol = k.CodigoRol);

IF EXISTS (SELECT 1 FROM Contabilidad.ClaseCuentaProducto k
           WHERE k.Estado = 'A' AND NOT EXISTS (SELECT 1 FROM Contabilidad.CuentasContables c WHERE c.CodigoCuenta = k.CuentaBase))
    THROW 57520, 'Hay clases contables con una cuenta base que no existe en el catálogo.', 1;
GO

/* 5. Reglas de vínculos por grupo */
IF OBJECT_ID('ProductosFinancieros.trg_ProductoSeguro_SoloCredito') IS NOT NULL
    DROP TRIGGER ProductosFinancieros.trg_ProductoSeguro_SoloCredito;
GO
CREATE OR ALTER TRIGGER ProductosFinancieros.trg_ProductoSeguro_Grupo ON ProductosFinancieros.ProductoSeguro
AFTER INSERT, UPDATE AS
BEGIN
 SET NOCOUNT ON;
 IF EXISTS(SELECT 1 FROM inserted v
           JOIN Credito.Seguro g ON g.IdSeguro = v.IdSeguro
           LEFT JOIN ProductosFinancieros.SubProducto s ON s.IdSubProducto = v.IdSubProducto
           JOIN ProductosFinancieros.Producto p ON p.IdProducto = COALESCE(v.IdProducto, s.IdProducto)
           WHERE v.Estado = 'A' AND g.IdGrupoProducto IS NOT NULL AND ISNULL(p.IdGrupoProducto, 0) <> g.IdGrupoProducto)
  THROW 57284, N'SEGURO_NO_APLICA: el seguro pertenece a otro producto.', 1;
END;
GO
CREATE OR ALTER TRIGGER ProductosFinancieros.trg_ProductoComision_NoCredito ON ProductosFinancieros.ProductoComision
AFTER INSERT, UPDATE AS
BEGIN
 SET NOCOUNT ON;
 /* Res. 165-2015-F art. 12: se prohíbe cobrar comisiones por operaciones de crédito; los
    recargos (gastos de cobranza) sí se vinculan. */
 IF EXISTS(SELECT 1 FROM inserted v
           JOIN Transacciones.Comisiones c ON c.IdComision = v.IdComision
           LEFT JOIN ProductosFinancieros.SubProducto s ON s.IdSubProducto = v.IdSubProducto
           JOIN ProductosFinancieros.Producto p ON p.IdProducto = COALESCE(v.IdProducto, s.IdProducto)
           WHERE v.Estado = 'A' AND p.TipoProducto = 'Credito' AND c.Naturaleza = 'COMISION')
  THROW 57285, N'COMISION_NO_APLICA_CREDITO: se prohíbe cobrar comisiones por operaciones de crédito.', 1;
 IF EXISTS(SELECT 1 FROM inserted v
           JOIN Transacciones.Comisiones c ON c.IdComision = v.IdComision
           LEFT JOIN ProductosFinancieros.SubProducto s ON s.IdSubProducto = v.IdSubProducto
           JOIN ProductosFinancieros.Producto p ON p.IdProducto = COALESCE(v.IdProducto, s.IdProducto)
           WHERE v.Estado = 'A' AND c.IdGrupoProducto IS NOT NULL AND ISNULL(p.IdGrupoProducto, 0) <> c.IdGrupoProducto)
  THROW 57286, N'COMISION_NO_APLICA: la comisión pertenece a otro producto.', 1;
END;
GO
CREATE OR ALTER TRIGGER Contabilidad.trg_CuentaProducto_Reglas ON Contabilidad.CuentaProducto
AFTER INSERT, UPDATE AS
BEGIN
 SET NOCOUNT ON;
 /* Cada asignación activa con su clase y su producto efectivo (el del modelo, si viene por
    modelo): una sola lectura para todas las reglas. */
 SELECT n.IdCuentaProducto AS Fila, n.IdClase AS Clase, n.IdProducto AS Producto,
        n.IdSubProducto AS Modelo, n.IdCuentaContable AS Cuenta,
        n.VigenciaDesde AS Desde, ISNULL(n.VigenciaHasta, '99991231') AS Hasta,
        COALESCE(n.IdProducto, m.IdProducto) AS Efectivo,
        c.Nivel, c.CodigoRol AS Rol, c.CuentaBase AS Base, c.SegmentoCredito AS Segmento,
        c.IdTipoProducto AS TipoClase
 INTO #nuevas
 FROM inserted AS n
 JOIN Contabilidad.ClaseCuentaProducto AS c ON c.IdClase = n.IdClase
 LEFT JOIN ProductosFinancieros.SubProducto AS m ON m.IdSubProducto = n.IdSubProducto
 WHERE n.Estado = 'A';

 -- La cuenta: activa, imputable, de último nivel y dentro de la rama del rol
 IF EXISTS (SELECT 1 FROM #nuevas AS x
            JOIN Contabilidad.CuentasContables AS cc ON cc.IdCuentaContable = x.Cuenta
            WHERE cc.Estado = 0 OR cc.EsImputable = 0 OR cc.CodigoCuenta NOT LIKE x.Base + '%'
               OR EXISTS (SELECT 1 FROM Contabilidad.CuentasContables AS hija WHERE hija.IdCuentaSuperior = cc.IdCuentaContable))
  THROW 56401, N'CUENTA_NO_CORRESPONDE: la cuenta debe ser activa, imputable, del último nivel y de la rama del rol.', 1;

 IF EXISTS (SELECT 1 FROM #nuevas WHERE Nivel = 'PRODUCTO' AND Efectivo IS NULL)
  THROW 56402, N'ROL_POR_PRODUCTO: este rol se asigna a cada producto.', 1;

 /* Tipo del producto = tipo de la clase. La tarjeta de crédito usa además las clases de
    crédito de consumo; el crédito, solo las de su segmento. */
 IF EXISTS (SELECT 1 FROM #nuevas AS x
            JOIN ProductosFinancieros.Producto AS pr ON pr.IdProducto = x.Efectivo
            JOIN ProductosFinancieros.TipoProducto AS tpr ON tpr.IdTipoProducto = pr.IdTipoProducto
            JOIN ProductosFinancieros.TipoProducto AS tcl ON tcl.IdTipoProducto = x.TipoClase
            LEFT JOIN Credito.TipoCredito AS tcr ON tcr.IdTipoCredito = pr.IdTipoCredito
            WHERE (pr.IdTipoProducto <> x.TipoClase
                   AND NOT (tcl.Codigo = 'CREDITO' AND tpr.Codigo = 'TARJETA' AND x.Segmento = 'CONSUMO'
                            AND (pr.TipoTarjeta = 'Credito' OR (pr.TipoTarjeta IS NULL AND x.Modelo IS NOT NULL))))
               OR (tpr.Codigo = 'CREDITO' AND x.Segmento IS NOT NULL AND ISNULL(tcr.Segmento, '') <> x.Segmento))
  THROW 56403, N'ROL_NO_APLICA: el rol no corresponde al tipo del producto.', 1;

 -- Una sola asignación vigente por rol y alcance
 IF EXISTS (SELECT 1 FROM #nuevas AS x
            JOIN Contabilidad.CuentaProducto AS otra
              ON otra.IdClase = x.Clase AND otra.IdCuentaProducto <> x.Fila AND otra.Estado = 'A'
             AND ISNULL(otra.IdProducto, 0) = ISNULL(x.Producto, 0) AND ISNULL(otra.IdSubProducto, 0) = ISNULL(x.Modelo, 0)
            WHERE otra.VigenciaDesde <= x.Hasta AND x.Desde <= ISNULL(otra.VigenciaHasta, '99991231'))
  THROW 56404, N'VIGENCIA_SOLAPADA: ya hay una asignación vigente para ese rol y alcance.', 1;

 -- El capital de un producto no se comparte con otro
 IF EXISTS (SELECT 1 FROM #nuevas AS x
            JOIN Contabilidad.CuentaProducto AS otra
              ON otra.IdCuentaContable = x.Cuenta AND otra.IdCuentaProducto <> x.Fila AND otra.Estado = 'A'
            JOIN Contabilidad.ClaseCuentaProducto AS co ON co.IdClase = otra.IdClase AND co.CodigoRol = 'CAPITAL'
            LEFT JOIN ProductosFinancieros.SubProducto AS mo ON mo.IdSubProducto = otra.IdSubProducto
            WHERE x.Rol = 'CAPITAL' AND ISNULL(COALESCE(otra.IdProducto, mo.IdProducto), 0) <> ISNULL(x.Efectivo, 0))
  THROW 56405, N'CUENTA_YA_ASIGNADA: el capital de un producto no se comparte con otro.', 1;
END;
GO

COMMIT TRANSACTION;
