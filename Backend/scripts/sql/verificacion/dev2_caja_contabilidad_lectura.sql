/* backend-dev2, CooperativaDB. Ejecutar el lote completo con permisos de lectura.
   @Hoy es exclusivo para los cierres pendientes. Las vistas operativas son
   actuales, no reconstruyen saldos historicos. Ejecutar en un corte estable.
   Los resultados son agregados y no incluyen numeros de cuenta de socios. */
IF DB_NAME() <> N'CooperativaDB'
    THROW 50001, 'Seleccionar CooperativaDB en el servidor de backend-dev2.', 1;

DECLARE @Ahora datetime2 = SYSUTCDATETIME();
DECLARE @Hoy date = CONVERT(date, DATEADD(hour, -5, @Ahora));
SELECT DB_NAME() AS Base, @Ahora AS ConsultaUTC, @Hoy AS HoyEcuador,
       COL_LENGTH('Cuentas.Retencion','MontoPagado') AS BytesMontoPagado,
       CASE WHEN OBJECT_DEFINITION(OBJECT_ID('Cuentas.vw_RetenidoDescuadrado'))
                 LIKE '%MontoPagado%' THEN 1
            WHEN OBJECT_DEFINITION(OBJECT_ID('Cuentas.vw_RetenidoDescuadrado'))
                 IS NOT NULL THEN 0 END AS VistaConsideraPagos;

-- Diferencia positiva: saldo retenido superior al remanente activo.
-- La fila con AgrupadoTotal=1 incluye todas las diferencias, incluso si no hay filas.
SELECT GROUPING(SaldoRetenido-SumaRetenciones) AS AgrupadoTotal,
       SaldoRetenido-SumaRetenciones AS DiferenciaPorCuenta, COUNT_BIG(*) AS Cuentas,
       COALESCE(SUM(SaldoRetenido-SumaRetenciones),0) AS Neto,
       COALESCE(SUM(ABS(SaldoRetenido-SumaRetenciones)),0) AS Absoluto
FROM Cuentas.vw_RetenidoDescuadrado
GROUP BY GROUPING SETS ((SaldoRetenido-SumaRetenciones), ());

-- Contraste independiente del saldo operativo con el ultimo movimiento.
SELECT COUNT_BIG(*) AS CuentasConDiferencia,
       COALESCE(SUM(ABS(Diferencia)),0) AS Absoluto
FROM Cuentas.vw_ConciliacionSaldos WHERE Diferencia<>0;

-- E4-08: comparar tambien los mayores con el neto propio mas el de sus hijas.
-- No sumar diferencias entre niveles: el mismo movimiento llega a varios padres.
WITH Lineas AS (
    SELECT m.IdCuentaContable,
           SUM(CASE WHEN m.TipoMovimiento='DEBITO' THEN m.Monto ELSE -m.Monto END) AS Neto
    FROM Contabilidad.MovimientosContables m
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
    WHERE a.Estado IN ('CONTABILIZADO','REVERSADO')
    GROUP BY m.IdCuentaContable
), Arbol AS (
    SELECT c.IdCuentaContable,c.IdCuentaSuperior,l.Neto
    FROM Contabilidad.CuentasContables c JOIN Lineas l ON l.IdCuentaContable=c.IdCuentaContable
    UNION ALL
    SELECT p.IdCuentaContable,p.IdCuentaSuperior,h.Neto
    FROM Arbol h JOIN Contabilidad.CuentasContables p ON p.IdCuentaContable=h.IdCuentaSuperior
), Comparacion AS (
    SELECT c.CodigoCuenta,c.Estado,c.EsImputable,c.Saldo,
           CASE WHEN c.Naturaleza='DEUDORA' THEN COALESCE(SUM(a.Neto),0)
                ELSE -COALESCE(SUM(a.Neto),0) END AS SaldoConHijas
    FROM Contabilidad.CuentasContables c LEFT JOIN Arbol a ON a.IdCuentaContable=c.IdCuentaContable
    GROUP BY c.IdCuentaContable,c.CodigoCuenta,c.Estado,c.EsImputable,c.Saldo,c.Naturaleza
)
SELECT COUNT(*) OVER () AS TotalDiferencias,CodigoCuenta,Estado,EsImputable,Saldo,SaldoConHijas
FROM Comparacion WHERE Saldo<>SaldoConHijas ORDER BY CodigoCuenta
OPTION (MAXRECURSION 32);

-- Conciliacion global y por clase. El padre historico se muestra por separado.
SELECT Contable, Bovedas, CajasAbiertas, Gavetas, Fisico, Diferencia
FROM Contabilidad.vw_ConciliacionEfectivo;

WITH Libro AS (
    SELECT c.CodigoCuenta, f.Fecha,
           CASE m.TipoMovimiento WHEN 'DEBITO' THEN m.Monto ELSE -m.Monto END AS Neto
    FROM Contabilidad.MovimientosContables m
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
    JOIN Contabilidad.FechaContable f ON f.IdFechaContable=a.IdFechaContable
    JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
    WHERE a.Estado IN ('CONTABILIZADO','REVERSADO')
      AND c.CodigoCuenta IN ('110105','11010505','11010510','11010515')
)
SELECT v.Codigo, v.Clase, COALESCE(SUM(l.Neto),0) AS MayorActual,
       SUM(CASE WHEN l.Fecha<=@Hoy THEN l.Neto ELSE 0 END) AS MayorHastaHoy,
       SUM(CASE WHEN l.Fecha>@Hoy THEN l.Neto ELSE 0 END) AS NetoFuturo,
       v.Fisico, COALESCE(SUM(l.Neto),0)-v.Fisico AS DiferenciaActual
FROM Contabilidad.vw_ConciliacionEfectivo e
CROSS APPLY (VALUES ('110105','Padre',NULL),('11010505','Bovedas',e.Bovedas),
                    ('11010510','Cajas',e.CajasAbiertas),('11010515','Gavetas',e.Gavetas))
    v(Codigo,Clase,Fisico)
LEFT JOIN Libro l ON l.CodigoCuenta=v.Codigo
GROUP BY v.Codigo,v.Clase,v.Fisico ORDER BY v.Codigo;

-- Fechas futuras, borradores y descuadres individuales que podrian compensarse.
SELECT f.Fecha, a.Estado, COUNT_BIG(*) AS Asientos,
       SUM(ABS(a.TotalDebito-a.TotalCredito)) AS DescuadreAbsoluto
FROM Contabilidad.AsientoContable a
JOIN Contabilidad.FechaContable f ON f.IdFechaContable=a.IdFechaContable
WHERE f.Fecha>@Hoy OR a.Estado IN ('BORRADOR','PENDIENTE_APROBACION')
   OR a.TotalDebito<>a.TotalCredito
GROUP BY f.Fecha,a.Estado ORDER BY f.Fecha,a.Estado;

-- Mes vigente separado de los meses vencidos. Conservar periodos sin calendario.
SELECT p.Anio,p.Mes,p.Estado,
       CASE WHEN EOMONTH(DATEFROMPARTS(p.Anio,p.Mes,1))<@Hoy
            THEN 'VENCIDO' ELSE 'EN_CURSO' END AS Situacion,
       COUNT(f.IdFechaContable) AS DiasContablesAnteriores,
       COUNT(CASE WHEN ISNULL(d.Estado,'')<>'CERRADO' THEN f.IdFechaContable END) AS Pendientes,
       MIN(CASE WHEN ISNULL(d.Estado,'')<>'CERRADO' THEN f.Fecha END) AS PrimeroPendiente,
       MAX(CASE WHEN ISNULL(d.Estado,'')<>'CERRADO' THEN f.Fecha END) AS UltimoPendiente
FROM Contabilidad.PeriodoContable p
LEFT JOIN Contabilidad.FechaContable f ON f.Anio=p.Anio AND f.Mes=p.Mes
    AND f.EsDiaContable=1 AND f.Fecha<@Hoy
LEFT JOIN Contabilidad.CierreDiario d ON d.IdFechaContable=f.IdFechaContable
WHERE p.Estado='ABIERTO' AND DATEFROMPARTS(p.Anio,p.Mes,1)<=@Hoy
GROUP BY p.Anio,p.Mes,p.Estado ORDER BY p.Anio,p.Mes;

-- Confirmar la cadena institucional y la imputabilidad antes de configurar.
SELECT v.Codigo,v.PadreEsperado,p.CodigoCuenta AS PadreReal,c.Naturaleza,
       c.Estado,c.EsImputable,
       CASE WHEN c.IdCuentaContable IS NULL THEN 'AUSENTE'
            WHEN ISNULL(p.CodigoCuenta,'')<>v.PadreEsperado THEN 'REVISAR PADRE'
            WHEN c.Naturaleza<>v.Naturaleza THEN 'REVISAR NATURALEZA'
            WHEN v.EsHoja=1 AND (c.EsImputable<>1 OR c.Estado<>1 OR EXISTS
                (SELECT 1 FROM Contabilidad.CuentasContables h
                 WHERE h.IdCuentaSuperior=c.IdCuentaContable)) THEN 'REVISAR IMPUTACION'
            ELSE 'COINCIDE' END AS Resultado
FROM (VALUES ('190805','1908','DEUDORA',0),('19080505','190805','DEUDORA',1),
             ('199025','1990','DEUDORA',0),('19902505','199025','DEUDORA',1),
             ('299005','2990','ACREEDORA',1)) v(Codigo,PadreEsperado,Naturaleza,EsHoja)
LEFT JOIN Contabilidad.CuentasContables c ON c.CodigoCuenta=v.Codigo
LEFT JOIN Contabilidad.CuentasContables p ON p.IdCuentaContable=c.IdCuentaSuperior
ORDER BY v.Codigo;
