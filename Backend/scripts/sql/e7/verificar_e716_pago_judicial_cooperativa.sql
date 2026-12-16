/* CooperativaDB · solo lectura. Estado de E7-16 antes y después de configurar. */
SET NOCOUNT ON;
DECLARE @hoy date = CONVERT(date, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');
SELECT
    (SELECT COUNT(*) FROM Transacciones.TipoTransaccion WHERE CodigoTipo='Ejecucion_Retencion'
        AND Naturaleza='D' AND AfectaSaldo=1 AND Estado='A') AS TipoTransaccion,
    (SELECT COUNT(*) FROM Contabilidad.TiposAsiento WHERE Codigo='CUENTAS_RETENCION_PAGO'
        AND EsManual=0 AND Estado='A') AS TipoAsiento,
    (SELECT COUNT(*) FROM Contabilidad.ConceptoContable WHERE CodigoConcepto='CUENTAS_RETENCION_PAGO'
        AND Estado='Activo') AS Concepto;

SELECT c.CodigoCanal, t.Permitido, t.CodigoProcesamiento, t.CodigoTipoAsiento, t.PrefijoComprobante
FROM Transacciones.TipoTransaccionCanal t JOIN Canal.Canal c ON c.IdCanal=t.IdCanal
WHERE t.CodigoTipo='Ejecucion_Retencion';

SELECT v.Codigo,d.Estado,d.ObligatorioNatural,d.ObligatorioJuridico,
       CASE WHEN d.Estado='A' AND d.ObligatorioNatural=0 AND d.ObligatorioJuridico=0
            THEN 'OK' ELSE 'REVISAR' END AS Resultado
FROM (VALUES ('ORDEN_PAGO_JUDICIAL'),('LEVANTAMIENTO_JUDICIAL')) v(Codigo)
LEFT JOIN Catalogo.ClaseDocumentoCliente d ON d.Codigo=v.Codigo;

SELECT p.IdPlantillaAsiento, p.Version, p.Estado, p.VigenciaDesde, p.VigenciaHasta, p.AprobadoPor,
       d.Orden, d.TipoMovimiento, d.OrigenCuenta, d.CodigoRol, d.ComponenteImporte, d.IdCuentaContable,
       CASE WHEN p.Estado=1 AND p.AprobadoPor IS NOT NULL AND p.VigenciaDesde<=@hoy
                 AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta>=@hoy) THEN 'VIGENTE' ELSE 'NO VIGENTE' END AS Situacion
FROM Contabilidad.PlantillaAsiento p
LEFT JOIN Contabilidad.PlantillaAsientoDetalle d ON d.IdPlantillaAsiento=p.IdPlantillaAsiento
WHERE p.CodigoPlantilla='CUENTAS_RETENCION_PAGO'
ORDER BY p.Version, d.Orden;

SELECT TOP (50) r.IdRetencion, r.IdCuenta, r.Estado, r.Monto, r.MontoSolicitado, r.Origen,
       r.FechaInicio, r.FechaFin, r.DocumentoReferencia
FROM Cuentas.Retencion r
WHERE r.TipoRetencion='OrdenJudicial' AND r.Estado IN ('Activa','Ejecutada')
ORDER BY r.IdRetencion DESC;
