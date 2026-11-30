/* Segmentos de crédito SEPS (2026-11-29).

   Credito.SegmentoCredito: los 12 segmentos que ofrece la cooperativa, agrupados en
   Productivo, Consumo, Educativo, Vivienda y Microcrédito. Cada uno apunta a la cartera
   contable en la que registra (SegmentoContable): VI y VS a vivienda de interés social y
   público (1408), IN a inmobiliario (1403), los productivos a 1401, etc.

   El subproducto de crédito (su tipo de crédito) guarda el segmento elegido en
   TipoCredito.Subsegmento; TipoCredito.Segmento sigue siendo la cartera contable, que es lo
   que leen las clases contables. Se agrega la cartera EDUCATIVO (1473…1489). Es aditiva: el
   código anterior sigue funcionando. Después correr 03_cuentas_contables_por_tipo.sql para
   asignar las cuentas por tipo del segmento educativo. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57521, 'Falta confirmar la base destino (segmentos de crédito).', 1;

BEGIN TRANSACTION;
SET NOCOUNT ON;

IF OBJECT_ID('Credito.SegmentoCredito') IS NULL
    CREATE TABLE Credito.SegmentoCredito (
        Codigo varchar(2) NOT NULL CONSTRAINT PK_SegmentoCredito PRIMARY KEY,
        Nombre varchar(60) NOT NULL,
        Grupo varchar(15) NOT NULL
            CONSTRAINT CK_SegmentoCredito_Grupo CHECK (Grupo IN ('PRODUCTIVO', 'CONSUMO', 'EDUCATIVO', 'VIVIENDA', 'MICROCREDITO')),
        SegmentoContable varchar(15) NOT NULL
            CONSTRAINT CK_SegmentoCredito_Contable CHECK (SegmentoContable IN ('CONSUMO', 'MICROCREDITO', 'INMOBILIARIO', 'VIVIENDA_IP', 'PRODUCTIVO', 'EDUCATIVO')),
        Orden smallint NOT NULL CONSTRAINT DF_SegmentoCredito_Orden DEFAULT (100),
        Estado char(1) NOT NULL CONSTRAINT DF_SegmentoCredito_Estado DEFAULT ('A')
            CONSTRAINT CK_SegmentoCredito_Estado CHECK (Estado IN ('A', 'I'))
    );

-- La cartera educativa se suma a las que ya tienen clases contables
ALTER TABLE Credito.TipoCredito DROP CONSTRAINT CK_TipoCredito_Segmento;
ALTER TABLE Credito.TipoCredito ADD CONSTRAINT CK_TipoCredito_Segmento
    CHECK (Segmento IN ('CONSUMO', 'MICROCREDITO', 'INMOBILIARIO', 'VIVIENDA_IP', 'PRODUCTIVO', 'EDUCATIVO'));
ALTER TABLE Contabilidad.ClaseCuentaProducto DROP CONSTRAINT CK_ClaseCuentaProducto_Segmento;
ALTER TABLE Contabilidad.ClaseCuentaProducto ADD CONSTRAINT CK_ClaseCuentaProducto_Segmento
    CHECK (SegmentoCredito IS NULL OR SegmentoCredito IN ('CONSUMO', 'MICROCREDITO', 'INMOBILIARIO', 'VIVIENDA_IP', 'PRODUCTIVO', 'EDUCATIVO'));

IF COL_LENGTH('Credito.TipoCredito', 'Subsegmento') IS NULL
    ALTER TABLE Credito.TipoCredito ADD Subsegmento varchar(2) NULL
        CONSTRAINT FK_TipoCredito_Subsegmento REFERENCES Credito.SegmentoCredito (Codigo);
GO

SET NOCOUNT ON;
MERGE Credito.SegmentoCredito AS d
USING (VALUES ('CP', 'Productivo corporativo', 'PRODUCTIVO', 'PRODUCTIVO', 10),
              ('EP', 'Productivo empresarial', 'PRODUCTIVO', 'PRODUCTIVO', 20),
              ('PY', 'Productivo PYMES', 'PRODUCTIVO', 'PRODUCTIVO', 30),
              ('CO', 'Consumo', 'CONSUMO', 'CONSUMO', 40),
              ('EC', 'Educativo', 'EDUCATIVO', 'EDUCATIVO', 50),
              ('ES', 'Educativo social', 'EDUCATIVO', 'EDUCATIVO', 60),
              ('VI', 'Vivienda de interés público', 'VIVIENDA', 'VIVIENDA_IP', 70),
              ('VS', 'Vivienda de interés social', 'VIVIENDA', 'VIVIENDA_IP', 80),
              ('IN', 'Inmobiliario', 'VIVIENDA', 'INMOBILIARIO', 90),
              ('MI', 'Microcrédito minorista', 'MICROCREDITO', 'MICROCREDITO', 100),
              ('AS', 'Microcrédito de acumulación simple', 'MICROCREDITO', 'MICROCREDITO', 110),
              ('AA', 'Microcrédito de acumulación ampliada', 'MICROCREDITO', 'MICROCREDITO', 120))
    AS o (Codigo, Nombre, Grupo, SegmentoContable, Orden)
   ON d.Codigo = o.Codigo
WHEN NOT MATCHED THEN INSERT (Codigo, Nombre, Grupo, SegmentoContable, Orden)
    VALUES (o.Codigo, o.Nombre, o.Grupo, o.SegmentoContable, o.Orden);

-- Tipos de crédito ya creados: el segmento por defecto de su cartera
UPDATE Credito.TipoCredito
SET Subsegmento = CASE Segmento WHEN 'PRODUCTIVO' THEN 'EP' WHEN 'INMOBILIARIO' THEN 'IN'
                                WHEN 'VIVIENDA_IP' THEN 'VI' WHEN 'MICROCREDITO' THEN 'MI' ELSE 'CO' END
WHERE Subsegmento IS NULL;
GO

/* Clases contables de la cartera educativa: las de consumo con su rama SEPS */
SET NOCOUNT ON;
DECLARE @credito int = (SELECT IdTipoProducto FROM ProductosFinancieros.TipoProducto WHERE Codigo = 'CREDITO');
WITH rama (Consumo, Educativo) AS (
    SELECT * FROM (VALUES ('1402', '1473'), ('1410', '1475'), ('1418', '1477'), ('1426', '1479'), ('1434', '1481'),
                          ('1442', '1483'), ('1450', '1485'), ('1458', '1487'), ('1466', '1489'),
                          ('160310', '160341'), ('510410', '510428'), ('149910', '149955'), ('440220', '440245'),
                          ('710910', '710941'), ('640410', '640445')) AS v (Consumo, Educativo))
INSERT Contabilidad.ClaseCuentaProducto (IdTipoProducto, IdTipoCredito, SegmentoCredito, CodigoRol, Situacion,
    Condicion, Tramo, CuentaBase, Nivel, Obligatorio, SoloConTasa, Orden, Estado)
SELECT base.IdTipoProducto, NULL, 'EDUCATIVO', base.CodigoRol, base.Situacion, base.Condicion, base.Tramo,
       ISNULL(exacta.Educativo, ISNULL(raiz.Educativo + SUBSTRING(base.CuentaBase, 5, 30), base.CuentaBase)),
       base.Nivel, base.Obligatorio, base.SoloConTasa, base.Orden, base.Estado
FROM Contabilidad.ClaseCuentaProducto AS base
LEFT JOIN rama AS exacta ON exacta.Consumo = base.CuentaBase
LEFT JOIN rama AS raiz ON LEN(raiz.Consumo) = 4 AND LEN(base.CuentaBase) > 4 AND raiz.Consumo = LEFT(base.CuentaBase, 4)
WHERE base.IdTipoProducto = @credito AND base.SegmentoCredito = 'CONSUMO' AND base.Estado = 'A'
  AND NOT EXISTS (SELECT 1 FROM Contabilidad.ClaseCuentaProducto AS ya
                  WHERE ya.IdTipoProducto = base.IdTipoProducto AND ya.SegmentoCredito = 'EDUCATIVO'
                    AND ya.CodigoRol = base.CodigoRol AND ISNULL(ya.Situacion, '') = ISNULL(base.Situacion, '')
                    AND ISNULL(ya.Condicion, '') = ISNULL(base.Condicion, '') AND ISNULL(ya.Tramo, 0) = ISNULL(base.Tramo, 0));

IF EXISTS (SELECT 1 FROM Contabilidad.ClaseCuentaProducto AS k
           WHERE k.SegmentoCredito = 'EDUCATIVO'
             AND NOT EXISTS (SELECT 1 FROM Contabilidad.CuentasContables AS c WHERE c.CodigoCuenta = k.CuentaBase))
    THROW 57521, 'Hay clases de cartera educativa con una cuenta base que no existe en el catálogo.', 1;
GO

COMMIT TRANSACTION;
