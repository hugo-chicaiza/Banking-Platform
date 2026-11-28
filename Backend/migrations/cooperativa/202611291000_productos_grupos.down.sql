/* Revierte 202611291000_productos_grupos. Solo fuera de producción y antes de cargar
   productos de inversión o clases por segmento en uso: borra esas filas. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57520, 'Falta confirmar la base destino (grupos de productos).', 1;

BEGIN TRANSACTION;
IF OBJECT_ID('ProductosFinancieros.trg_ProductoSeguro_Grupo') IS NOT NULL
    DROP TRIGGER ProductosFinancieros.trg_ProductoSeguro_Grupo;
GO
CREATE OR ALTER TRIGGER ProductosFinancieros.trg_ProductoSeguro_SoloCredito ON ProductosFinancieros.ProductoSeguro
AFTER INSERT, UPDATE AS
BEGIN
 SET NOCOUNT ON;
 IF EXISTS(SELECT 1 FROM inserted v
           LEFT JOIN ProductosFinancieros.SubProducto s ON s.IdSubProducto=v.IdSubProducto
           JOIN ProductosFinancieros.Producto p ON p.IdProducto=COALESCE(v.IdProducto,s.IdProducto)
           JOIN ProductosFinancieros.TipoProducto t ON t.IdTipoProducto=p.IdTipoProducto
           WHERE v.Estado='A' AND t.Codigo<>'CREDITO' AND NOT (t.Codigo='TARJETA' AND ISNULL(s.CodigoSubProducto,'') LIKE 'TCR%'))
  THROW 57284,N'SEGURO_SOLO_CREDITO: los seguros se exigen en operaciones de crédito.',1;
END;
GO
CREATE OR ALTER TRIGGER ProductosFinancieros.trg_ProductoComision_NoCredito ON ProductosFinancieros.ProductoComision
AFTER INSERT, UPDATE AS
BEGIN
 SET NOCOUNT ON;
 IF EXISTS(SELECT 1 FROM inserted v
           LEFT JOIN ProductosFinancieros.SubProducto s ON s.IdSubProducto=v.IdSubProducto
           JOIN ProductosFinancieros.Producto p ON p.IdProducto=COALESCE(v.IdProducto,s.IdProducto)
           JOIN ProductosFinancieros.TipoProducto t ON t.IdTipoProducto=p.IdTipoProducto
           WHERE v.Estado='A' AND t.Codigo='CREDITO')
  THROW 57285,N'COMISION_NO_APLICA_CREDITO: se prohíbe cobrar comisiones por operaciones de crédito.',1;
END;
GO
CREATE OR ALTER TRIGGER Contabilidad.trg_CuentaProducto_Reglas ON Contabilidad.CuentaProducto
AFTER INSERT, UPDATE AS
BEGIN
 SET NOCOUNT ON;
 DECLARE @a TABLE (IdCuentaProducto int PRIMARY KEY, IdClase int, IdProducto int, IdSubProducto int, IdCuentaContable int,
                   VigenciaDesde date, VigenciaHasta date, ProductoEfectivo int);
 INSERT @a SELECT i.IdCuentaProducto,i.IdClase,i.IdProducto,i.IdSubProducto,i.IdCuentaContable,i.VigenciaDesde,i.VigenciaHasta,
        COALESCE(i.IdProducto,s.IdProducto)
 FROM inserted i LEFT JOIN ProductosFinancieros.SubProducto s ON s.IdSubProducto=i.IdSubProducto WHERE i.Estado='A';
 IF EXISTS(SELECT 1 FROM @a a JOIN Contabilidad.ClaseCuentaProducto k ON k.IdClase=a.IdClase
           JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=a.IdCuentaContable
           WHERE c.Estado=0 OR c.EsImputable=0 OR LEFT(c.CodigoCuenta,LEN(k.CuentaBase))<>k.CuentaBase
              OR EXISTS(SELECT 1 FROM Contabilidad.CuentasContables h WHERE h.IdCuentaSuperior=c.IdCuentaContable))
  THROW 56401,N'CUENTA_NO_CORRESPONDE: la cuenta debe ser activa, imputable, del último nivel y de la rama del rol.',1;
 IF EXISTS(SELECT 1 FROM @a a JOIN Contabilidad.ClaseCuentaProducto k ON k.IdClase=a.IdClase
           WHERE k.Nivel='PRODUCTO' AND a.ProductoEfectivo IS NULL)
  THROW 56402,N'ROL_POR_PRODUCTO: este rol se asigna a cada producto.',1;
 IF EXISTS(SELECT 1 FROM @a a JOIN Contabilidad.ClaseCuentaProducto k ON k.IdClase=a.IdClase
           JOIN ProductosFinancieros.Producto p ON p.IdProducto=a.ProductoEfectivo
           JOIN ProductosFinancieros.TipoProducto tp ON tp.IdTipoProducto=p.IdTipoProducto
           JOIN ProductosFinancieros.TipoProducto tk ON tk.IdTipoProducto=k.IdTipoProducto
           WHERE NOT (p.IdTipoProducto=k.IdTipoProducto OR (tk.Codigo='CREDITO' AND tp.Codigo='TARJETA' AND a.IdSubProducto IS NOT NULL))
              OR (k.IdTipoCredito IS NOT NULL AND tp.Codigo='CREDITO' AND ISNULL(p.IdTipoCredito,0)<>k.IdTipoCredito))
  THROW 56403,N'ROL_NO_APLICA: el rol no corresponde al tipo del producto.',1;
 IF EXISTS(SELECT 1 FROM @a a JOIN Contabilidad.CuentaProducto v ON v.IdClase=a.IdClase AND v.IdCuentaProducto<>a.IdCuentaProducto
           AND v.Estado='A' AND ISNULL(v.IdProducto,0)=ISNULL(a.IdProducto,0) AND ISNULL(v.IdSubProducto,0)=ISNULL(a.IdSubProducto,0)
           AND v.VigenciaDesde<=ISNULL(a.VigenciaHasta,'99991231') AND a.VigenciaDesde<=ISNULL(v.VigenciaHasta,'99991231'))
  THROW 56404,N'VIGENCIA_SOLAPADA: ya hay una asignación vigente para ese rol y alcance.',1;
 IF EXISTS(SELECT 1 FROM @a a JOIN Contabilidad.ClaseCuentaProducto k ON k.IdClase=a.IdClase AND k.CodigoRol='CAPITAL'
           JOIN Contabilidad.CuentaProducto v ON v.IdCuentaContable=a.IdCuentaContable AND v.IdCuentaProducto<>a.IdCuentaProducto AND v.Estado='A'
           JOIN Contabilidad.ClaseCuentaProducto kv ON kv.IdClase=v.IdClase AND kv.CodigoRol='CAPITAL'
           LEFT JOIN ProductosFinancieros.SubProducto sv ON sv.IdSubProducto=v.IdSubProducto
           WHERE ISNULL(COALESCE(v.IdProducto,sv.IdProducto),0)<>ISNULL(a.ProductoEfectivo,0))
  THROW 56405,N'CUENTA_YA_ASIGNADA: el capital de un producto no se comparte con otro.',1;
END;
GO

/* Clases por segmento y de depósito a plazo */
DELETE k FROM Contabilidad.ClaseCuentaProducto k
JOIN ProductosFinancieros.TipoProducto t ON t.IdTipoProducto = k.IdTipoProducto
WHERE t.Codigo = 'DEPOSITO_PLAZO' OR k.SegmentoCredito IN ('INMOBILIARIO', 'PRODUCTIVO', 'VIVIENDA_IP');
DROP INDEX UX_ClaseCuentaProducto ON Contabilidad.ClaseCuentaProducto;
UPDATE k SET IdTipoCredito = tc.IdTipoCredito
FROM Contabilidad.ClaseCuentaProducto k
JOIN Credito.TipoCredito tc ON tc.Segmento = k.SegmentoCredito
WHERE k.SegmentoCredito IS NOT NULL AND tc.CodigoTipoCredito IN ('CONSUMO', 'MICRO');
CREATE UNIQUE INDEX UX_ClaseCuentaProducto ON Contabilidad.ClaseCuentaProducto
    (IdTipoProducto, IdTipoCredito, CodigoRol, Situacion, Condicion, Tramo);
ALTER TABLE Contabilidad.ClaseCuentaProducto DROP CONSTRAINT CK_ClaseCuentaProducto_Segmento;
ALTER TABLE Contabilidad.ClaseCuentaProducto DROP COLUMN SegmentoCredito;

DROP INDEX UX_Producto_TipoCredito ON ProductosFinancieros.Producto;
CREATE INDEX IX_Producto_TipoCredito ON ProductosFinancieros.Producto (IdTipoCredito);

ALTER TABLE Transacciones.Comisiones DROP CONSTRAINT CK_Comisiones_Tipo;
ALTER TABLE Transacciones.Comisiones ADD CONSTRAINT CK_Comisiones_Tipo
    CHECK (TipoComision IN ('Retiro', 'Transferencia', 'Consulta', 'Mantenimiento', 'Emision Tarjeta',
                            'Reposicion Tarjeta', 'Otro'));
ALTER TABLE Credito.TasaInteres DROP CONSTRAINT CK_TasaInteres_TipoTasa;
ALTER TABLE Credito.TasaInteres ADD CONSTRAINT CK_TasaInteres_TipoTasa
    CHECK (TipoTasa IN ('CREDITO', 'AHORRO', 'TARJETA_COMPRA', 'TARJETA_AVANCE', 'TARJETA_DIFERIDO',
                        'TARJETA_EXTERIOR', 'TARJETA_MORA'));
DELETE FROM ProductosFinancieros.TipoProducto WHERE Codigo = 'DEPOSITO_PLAZO';
ALTER TABLE ProductosFinancieros.Producto DROP CONSTRAINT CK_Producto_Tipo;
ALTER TABLE ProductosFinancieros.Producto ADD CONSTRAINT CK_Producto_Tipo
    CHECK (TipoProducto IN ('Cuenta', 'Tarjeta', 'Credito'));

ALTER TABLE Credito.Seguro DROP CONSTRAINT FK_Seguro_GrupoProducto;
ALTER TABLE Credito.Seguro DROP COLUMN IdGrupoProducto;
ALTER TABLE Transacciones.Comisiones DROP CONSTRAINT FK_Comisiones_GrupoProducto, CK_Comisiones_Naturaleza, DF_Comisiones_Naturaleza;
ALTER TABLE Transacciones.Comisiones DROP COLUMN IdGrupoProducto, Naturaleza;
ALTER TABLE Credito.TipoCredito DROP CONSTRAINT CK_TipoCredito_Segmento, DF_TipoCredito_Segmento;
ALTER TABLE Credito.TipoCredito DROP COLUMN Segmento;
ALTER TABLE ProductosFinancieros.Producto DROP CONSTRAINT CK_Producto_TipoTarjeta, FK_Producto_GrupoProducto;
ALTER TABLE ProductosFinancieros.Producto DROP COLUMN TipoTarjeta, IdGrupoProducto;
DROP TABLE ProductosFinancieros.GrupoProducto;
GO

COMMIT TRANSACTION;
