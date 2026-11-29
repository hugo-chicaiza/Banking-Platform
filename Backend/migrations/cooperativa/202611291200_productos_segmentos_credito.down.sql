/* Revierte 202611291200_productos_segmentos_credito. Solo fuera de producción: borra las
   clases y asignaciones de la cartera educativa. Falla si algún tipo de crédito ya usa
   la cartera educativa. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57521, 'Falta confirmar la base destino (segmentos de crédito).', 1;

BEGIN TRANSACTION;
SET NOCOUNT ON;
IF EXISTS (SELECT 1 FROM Credito.TipoCredito WHERE Segmento = 'EDUCATIVO')
    THROW 57521, 'Hay tipos de crédito en la cartera educativa: cámbielos antes de revertir.', 1;

DELETE v FROM Contabilidad.CuentaProducto AS v
JOIN Contabilidad.ClaseCuentaProducto AS k ON k.IdClase = v.IdClase
WHERE k.SegmentoCredito = 'EDUCATIVO';
DELETE FROM Contabilidad.ClaseCuentaProducto WHERE SegmentoCredito = 'EDUCATIVO';

ALTER TABLE Contabilidad.ClaseCuentaProducto DROP CONSTRAINT CK_ClaseCuentaProducto_Segmento;
ALTER TABLE Contabilidad.ClaseCuentaProducto ADD CONSTRAINT CK_ClaseCuentaProducto_Segmento
    CHECK (SegmentoCredito IS NULL OR SegmentoCredito IN ('CONSUMO', 'MICROCREDITO', 'INMOBILIARIO', 'VIVIENDA_IP', 'PRODUCTIVO'));
ALTER TABLE Credito.TipoCredito DROP CONSTRAINT CK_TipoCredito_Segmento;
ALTER TABLE Credito.TipoCredito ADD CONSTRAINT CK_TipoCredito_Segmento
    CHECK (Segmento IN ('CONSUMO', 'MICROCREDITO', 'INMOBILIARIO', 'VIVIENDA_IP', 'PRODUCTIVO'));

ALTER TABLE Credito.TipoCredito DROP CONSTRAINT FK_TipoCredito_Subsegmento;
ALTER TABLE Credito.TipoCredito DROP COLUMN Subsegmento;
DROP TABLE Credito.SegmentoCredito;
COMMIT TRANSACTION;
