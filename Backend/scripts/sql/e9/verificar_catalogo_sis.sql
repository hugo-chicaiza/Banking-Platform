/* CooperativaDB · solo lectura. Ejecutar antes y después de 202612081400_e9_catalogo_sis.
   Guardar el resultado 3 de ambas corridas: las demás operaciones deben quedar idénticas. */
SET NOCOUNT ON;

-- 1. Base y canal SIS. Debe devolver una fila con Resultado = OK.
SELECT @@SERVERNAME AS Servidor, DB_NAME() AS Base, c.IdCanal AS IdCanalSIS,
       CASE WHEN c.Estado='A' AND c.RequiereJornadaCaja=0 AND c.RequiereTarjeta=0
                 AND c.RequierePin=0 AND c.RequiereTerminal=0
            THEN 'OK' ELSE 'REVISAR' END AS Resultado
FROM Canal.Canal c WHERE c.CodigoCanal='SIS';

-- 2. Filas de crédito. Antes: SIN APLICAR. Después: OK (Permitido = 0).
SELECT e.Tipo, t.IdCanal, t.Permitido, t.CodigoProcesamiento, t.PrefijoComprobante,
       t.CodigoTipoAsiento, t.CodigoMovimientoCaja,
       CASE WHEN t.CodigoTipo IS NULL THEN 'SIN APLICAR'
            WHEN t.CodigoProcesamiento<>e.Procesamiento OR t.CodigoTipoAsiento<>e.Plantilla
                 OR t.CodigoMovimientoCaja IS NOT NULL
                 OR COALESCE(t.PrefijoComprobante,'')<>e.Prefijo THEN 'INCOMPATIBLE'
            WHEN t.Permitido=1 THEN 'HABILITADA'
            ELSE 'OK' END AS Resultado
FROM (VALUES ('Desembolso_Credito','280000','DES','CREDITO_DESEMBOLSO_CUENTA'),
             ('Pago_Credito','500000','PCR','CREDITO_PAGO')) e(Tipo,Procesamiento,Prefijo,Plantilla)
LEFT JOIN (Transacciones.TipoTransaccionCanal t
           JOIN Canal.Canal c ON c.IdCanal=t.IdCanal AND c.CodigoCanal='SIS')
       ON t.CodigoTipo=e.Tipo;

-- 3. Resto del catálogo: igual antes y después. Conflicto debe ser NO en todas.
SELECT c.CodigoCanal, t.CodigoTipo, t.Permitido, t.CodigoProcesamiento, t.PrefijoComprobante,
       t.CodigoTipoAsiento, t.CodigoMovimientoCaja,
       CASE WHEN t.PrefijoComprobante IN ('DES','PCR')
                 AND t.CodigoTipo NOT IN ('Desembolso_Credito','Pago_Credito')
            THEN 'SI' ELSE 'NO' END AS Conflicto
FROM Transacciones.TipoTransaccionCanal t
JOIN Canal.Canal c ON c.IdCanal=t.IdCanal
WHERE NOT (c.CodigoCanal='SIS' AND t.CodigoTipo IN ('Desembolso_Credito','Pago_Credito'))
ORDER BY c.CodigoCanal, t.CodigoTipo;

-- 4. Plantilla y tipo de asiento de cada operación (códigos distintos en el desembolso).
SELECT e.Tipo, e.Plantilla AS PlantillaEsperada, p.Version, p.VigenciaDesde, p.VigenciaHasta,
       a.Codigo AS TipoAsiento, p.CreadoPor, p.AprobadoPor,
       CASE WHEN p.IdPlantillaAsiento IS NULL THEN 'FALTA'
            WHEN a.Codigo<>e.TipoAsiento OR a.Estado<>'A' OR a.EsManual<>0 THEN 'INCOMPATIBLE'
            WHEN p.AprobadoPor IS NULL THEN 'ACTIVA SIN APROBACION'
            ELSE 'OK' END AS Resultado
FROM (VALUES ('Desembolso_Credito','CREDITO_DESEMBOLSO_CUENTA','CREDITO_DESEMBOLSO'),
             ('Pago_Credito','CREDITO_PAGO','CREDITO_PAGO')) e(Tipo,Plantilla,TipoAsiento)
LEFT JOIN Contabilidad.PlantillaAsiento p ON p.CodigoPlantilla=e.Plantilla AND p.Estado=1
LEFT JOIN Contabilidad.TiposAsiento a ON a.IdTipoAsiento=p.IdTipoAsiento;

-- 5. Transacciones de crédito por SIS. Con alguna, el down se niega.
SELECT t.TipoTransaccion, t.Estado, COUNT(*) AS Cantidad
FROM Transacciones.Transaccion t
JOIN Canal.Canal c ON c.IdCanal=t.IdCanal AND c.CodigoCanal='SIS'
WHERE t.TipoTransaccion IN ('Desembolso_Credito','Pago_Credito')
GROUP BY t.TipoTransaccion, t.Estado;

-- 6. Prerrequisitos para poner Permitido = 1 (detalle en docs/e9-catalogo-sis.md).
SELECT x.Orden, x.Prerrequisito, x.Afecta,
       CASE WHEN x.Cantidad>0 THEN 'CUMPLE' ELSE 'PENDIENTE' END AS Resultado
FROM (
    SELECT 1 AS Orden, 'Bandas de cartera confirmadas' AS Prerrequisito,
           'Desembolso y pago' AS Afecta,
           (SELECT COUNT(*) FROM Credito.Configuracion
            WHERE Clase='bandas' AND Alcance=0 AND PorConfirmar=0
              AND VigenciaDesde<=CAST(SYSDATETIME() AS date)
              AND (VigenciaHasta IS NULL OR VigenciaHasta>=CAST(SYSDATETIME() AS date))) AS Cantidad
    UNION ALL
    SELECT 2, 'Impuesto SOLCA asociado a algún tipo o subproducto de crédito', 'Desembolso',
           (SELECT COUNT(*) FROM Credito.TipoCreditoImpuesto WHERE Estado='A')
         + (SELECT COUNT(*) FROM Credito.Configuracion WHERE Clase='impuestos')
    UNION ALL
    SELECT 3, 'Plantilla CREDITO_PAGO aprobada', 'Pago',
           (SELECT COUNT(*) FROM Contabilidad.PlantillaAsiento
            WHERE CodigoPlantilla='CREDITO_PAGO' AND Estado=1 AND AprobadoPor IS NOT NULL)
    UNION ALL
    SELECT 4, 'Cuenta contable de SEGUROS en algún subproducto', 'Pago con seguro',
           (SELECT COUNT(*) FROM Credito.CuentaPagoRubro
            WHERE CodigoRubro='SEGUROS' AND VigenciaHasta IS NULL)
    UNION ALL
    SELECT 5, 'Cuenta contable de IMPUESTOS en algún subproducto', 'Pago con impuesto en cuota',
           (SELECT COUNT(*) FROM Credito.CuentaPagoRubro
            WHERE CodigoRubro='IMPUESTOS' AND VigenciaHasta IS NULL)
    UNION ALL
    SELECT 6, 'Condiciones confirmadas (días de gracia) en algún subproducto', 'Pago con mora',
           (SELECT COUNT(*) FROM Credito.Configuracion WHERE Clase='condiciones' AND PorConfirmar=0)
    UNION ALL
    SELECT 7, 'Recargos de mora confirmados', 'Pago con mora',
           (SELECT COUNT(*) FROM Credito.Configuracion WHERE Clase='recargos' AND PorConfirmar=0)
) x
ORDER BY x.Orden;
