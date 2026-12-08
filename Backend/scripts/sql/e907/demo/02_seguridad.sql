-- SSMS: ejecutar despues del script 01 unicamente en el laboratorio local.
SET XACT_ABORT ON;
IF DB_NAME() <> N'SeguridadDB_E7_Actual_Lab'
    THROW 57907,'Seleccionar SeguridadDB_E7_Actual_Lab.',1;
BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT x.Codigo,x.Modulo,x.Severidad,1
FROM (VALUES ('CRE_DOCUMENTO_GENERADO', 'creditos', 'Sensible'),
             ('CRE_DOCUMENTO_DESCARGADO', 'creditos', 'Sensible')) x(Codigo,Modulo,Severidad)
WHERE NOT EXISTS(SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK) WHERE CodigoEvento=x.Codigo);
IF (SELECT COUNT(*) FROM Auditoria.TipoEvento WHERE CodigoEvento IN ('CRE_DOCUMENTO_GENERADO','CRE_DOCUMENTO_DESCARGADO')
    AND Modulo='creditos' AND Severidad='Sensible' AND EnTransaccion=1 AND Estado='A')<>2
    THROW 57907,'Catalogo de eventos de documento incompatible.',1;
COMMIT;
SELECT CodigoEvento,Estado,EnTransaccion FROM Auditoria.TipoEvento WHERE CodigoEvento IN ('CRE_DOCUMENTO_GENERADO','CRE_DOCUMENTO_DESCARGADO');
