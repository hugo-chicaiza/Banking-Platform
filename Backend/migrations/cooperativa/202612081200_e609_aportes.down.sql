SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57791,'Confirme la base destino de E6-09.',1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Cuentas.RedencionAportes) OR EXISTS (SELECT 1 FROM Contabilidad.AprobacionEstados)
    THROW 57791,'E6-09 tiene datos. No se pueden retirar las tablas.',1;
IF EXISTS (
    SELECT 1 FROM Parametros.Parametro p
    JOIN Parametros.ParametroValor v ON v.IdParametro=p.IdParametro
    WHERE p.Clave IN ('CTA_APORTE_TOPE_PORCENTAJE','CTA_REDENCION_TOPE_ANUAL_PORCENTAJE',
                      'CTA_REDENCION_TOPE_ACTIVO','CTA_SUBPRODUCTOS_REQUIEREN_CERTIFICADOS')
      AND (v.VigenciaDesde<>CONVERT(date,'19000101',112) OR v.IdSolicitud IS NOT NULL OR v.Estado<>'A'
           OR v.VigenciaHasta IS NOT NULL OR v.IdAgencia IS NOT NULL
           OR v.Valor<>CASE p.Clave WHEN 'CTA_REDENCION_TOPE_ACTIVO' THEN 'true'
                           WHEN 'CTA_SUBPRODUCTOS_REQUIEREN_CERTIFICADOS' THEN '[]' ELSE '5' END)
)
    THROW 57791,'Los parámetros de E6-09 tienen configuración aplicada.',1;
IF EXISTS (SELECT 1 FROM Transacciones.Transaccion WHERE TipoTransaccion IN ('Aporte_Certificado','Redencion_Certificado'))
    THROW 57791,'Existen movimientos de certificados de aportación.',1;
DELETE t FROM Transacciones.TipoTransaccionCanal t JOIN Canal.Canal c ON c.IdCanal=t.IdCanal
WHERE t.CodigoTipo='Redencion_Certificado' AND c.CodigoCanal='SIS'
  AND t.CodigoTipoAsiento='APORTE_REDENCION_AHORRO' AND t.PrefijoComprobante='RED';
-- Los tipos pueden estar referenciados por la configuración de E7-10.
DROP TABLE IF EXISTS Cuentas.PagoRedencion;
DROP TABLE IF EXISTS Cuentas.AsignacionRedencion;
DROP TABLE IF EXISTS Cuentas.RedencionAportes;
DROP TABLE IF EXISTS Contabilidad.AprobacionEstados;
DELETE v FROM Parametros.ParametroValor v JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
WHERE p.Clave IN ('CTA_APORTE_TOPE_PORCENTAJE','CTA_REDENCION_TOPE_ANUAL_PORCENTAJE',
                  'CTA_REDENCION_TOPE_ACTIVO','CTA_SUBPRODUCTOS_REQUIEREN_CERTIFICADOS');
DELETE FROM Parametros.Parametro
WHERE Clave IN ('CTA_APORTE_TOPE_PORCENTAJE','CTA_REDENCION_TOPE_ANUAL_PORCENTAJE',
                'CTA_REDENCION_TOPE_ACTIVO','CTA_SUBPRODUCTOS_REQUIEREN_CERTIFICADOS');
COMMIT TRANSACTION;
