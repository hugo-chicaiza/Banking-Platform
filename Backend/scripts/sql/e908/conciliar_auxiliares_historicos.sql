-- Solo lectura. Ejecutar en CooperativaDB antes de la reconstrucción y después
-- del bloque de vínculos. Incluye desembolsos activos y reversados, así como
-- créditos reconstruidos sin desembolso localizable. No filtra por IdCredito.
SET NOCOUNT ON;
IF DB_NAME() <> N'CooperativaDB'
    THROW 57731, 'Ejecute la conciliación en CooperativaDB.', 1;
IF OBJECT_ID(N'Credito.CreditoDesembolso', N'U') IS NULL
   OR OBJECT_ID(N'Credito.Credito', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.MovimientosContables', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.AsientoContable', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.CuentasContables', N'U') IS NULL
    THROW 57732, 'Faltan objetos E9-08 o del mayor contable para conciliar.', 1;

;WITH Desembolsos AS (
    SELECT d.IdDesembolso,d.IdSolicitud,d.Estado AS EstadoDesembolso,
           d.IdCredito AS IdCreditoDesembolso,d.IdTransaccionDesembolso,
           d.MontoDesembolsado,
           SUM(CASE WHEN d.Estado='DESEMBOLSADO' THEN CONVERT(bigint,1) ELSE 0 END)
             OVER (PARTITION BY d.IdSolicitud) AS DesembolsosActivosSolicitud,
           CASE WHEN d.IdTransaccionDesembolso IS NULL THEN CONVERT(bigint,0)
                ELSE COUNT_BIG(*) OVER (PARTITION BY d.IdTransaccionDesembolso) END AS UsosTransaccionOrigen
    FROM Credito.CreditoDesembolso d
    WHERE d.Estado IN ('DESEMBOLSADO','REVERSADO')
), Base AS (
    -- El IdCredito del desembolso es la relación primaria; la solicitud solo
    -- aporta el IdCredito esperado para señalar referencias nulas/cruzadas.
    SELECT d.IdDesembolso,d.IdSolicitud,d.EstadoDesembolso,
           d.IdCreditoDesembolso,c.IdCredito AS IdCreditoPorReferencia,
           cs.IdCredito AS IdCreditoEsperado,d.IdTransaccionDesembolso,
           d.MontoDesembolsado,c.MontoOriginal AS MontoCredito,
           d.DesembolsosActivosSolicitud,d.UsosTransaccionOrigen,
           CONVERT(varchar(24),'DESEMBOLSO') AS TipoRegistro
    FROM Desembolsos d
    LEFT JOIN Credito.Credito c ON c.IdCredito=d.IdCreditoDesembolso
    LEFT JOIN Credito.Credito cs ON cs.IdSolicitud=d.IdSolicitud

    UNION ALL

    -- No omitir créditos reconstructidos aunque ya no tengan un desembolso
    -- con estado DESEMBOLSADO/REVERSADO localizable.
    SELECT NULL,c.IdSolicitud,CONVERT(varchar(20),NULL),NULL,c.IdCredito,
           c.IdCredito,NULL,NULL,c.MontoOriginal,CONVERT(bigint,0),CONVERT(bigint,0),
           CONVERT(varchar(24),'CREDITO_SIN_DESEMBOLSO')
    FROM Credito.Credito c
    WHERE NOT EXISTS (
        SELECT 1 FROM Credito.CreditoDesembolso d
        WHERE d.IdSolicitud=c.IdSolicitud AND d.Estado IN ('DESEMBOLSADO','REVERSADO')
    )
), Cuotas AS (
    SELECT q.IdSolicitud,COUNT_BIG(*) AS CantidadCuotas,
           SUM(q.CapitalOriginal) AS CapitalCuotas,
           SUM(CASE WHEN q.IdCredito IS NULL THEN CONVERT(bigint,1) ELSE 0 END) AS CuotasSinVinculo,
           SUM(CASE WHEN c.IdCredito IS NOT NULL AND q.IdCredito IS NOT NULL
                         AND q.IdCredito<>c.IdCredito THEN CONVERT(bigint,1) ELSE 0 END) AS CuotasConVinculoIncorrecto
    FROM Credito.CreditoCuota q
    LEFT JOIN Credito.Credito c ON c.IdSolicitud=q.IdSolicitud
    GROUP BY q.IdSolicitud
), Transacciones AS (
    SELECT DISTINCT IdTransaccionDesembolso AS IdTransaccion
    FROM Base WHERE IdTransaccionDesembolso IS NOT NULL
), AsientosOrigen AS (
    SELECT t.IdTransaccion,a.IdAsientoContable
    FROM Transacciones t
    JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=t.IdTransaccion

    UNION

    SELECT DISTINCT t.IdTransaccion,a.IdAsientoContable
    FROM Transacciones t
    JOIN Contabilidad.MovimientosContables m ON m.IdTransaccion=t.IdTransaccion
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
), LineasMayor AS (
    -- Asiento original, incluso cuando su estado ya cambió a REVERSADO.
    SELECT t.IdTransaccion,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,m.IdAsientoContable,
           a.IdAsientoContable AS IdAsientoEncontrado,
           a.Estado,a.IdAsientoReversion,a.TotalDebito,a.TotalCredito
    FROM Transacciones t
    LEFT JOIN Contabilidad.MovimientosContables m ON m.IdTransaccion=t.IdTransaccion
    LEFT JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable

    UNION ALL

    -- Incluir líneas del asiento fuente cuya IdTransaccion histórica sea NULL.
    SELECT o.IdTransaccion,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,m.IdAsientoContable,a.IdAsientoContable,
           a.Estado,a.IdAsientoReversion,a.TotalDebito,a.TotalCredito
    FROM AsientosOrigen o
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=o.IdAsientoContable
    LEFT JOIN Contabilidad.MovimientosContables m
      ON m.IdAsientoContable=o.IdAsientoContable AND m.IdTransaccion IS NULL

    UNION ALL

    -- Asientos espejo: IdAsientoReversion del espejo referencia al original.
    SELECT o.IdTransaccion,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,m.IdAsientoContable,
           a.IdAsientoContable,a.Estado,a.IdAsientoReversion,a.TotalDebito,a.TotalCredito
    FROM AsientosOrigen o
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoReversion=o.IdAsientoContable
    JOIN Contabilidad.MovimientosContables m ON m.IdAsientoContable=a.IdAsientoContable
), Mayor AS (
    SELECT l.IdTransaccion,
           COUNT_BIG(l.IdMovimientoContable) AS Movimientos,
           COUNT(DISTINCT CASE WHEN l.Estado='CONTABILIZADO' THEN l.IdAsientoContable END) AS AsientosContabilizados,
           COUNT(DISTINCT CASE WHEN l.Estado NOT IN ('CONTABILIZADO','REVERSADO') THEN l.IdAsientoContable END) AS AsientosPendientes,
           COUNT(DISTINCT CASE WHEN l.Estado='REVERSADO' THEN l.IdAsientoContable END) AS AsientosReversados,
           COUNT(DISTINCT CASE WHEN l.IdAsientoReversion IS NOT NULL THEN l.IdAsientoContable END) AS AsientosEspejo,
           COUNT(DISTINCT CASE WHEN l.TotalDebito<>l.TotalCredito THEN l.IdAsientoContable END) AS AsientosDescuadrados,
           SUM(CASE WHEN l.IdMovimientoContable IS NOT NULL AND l.IdAsientoEncontrado IS NULL THEN CONVERT(bigint,1) ELSE 0 END) AS MovimientosSinAsiento,
           SUM(CASE WHEN l.IdMovimientoContable IS NOT NULL AND cc.IdCuentaContable IS NULL THEN CONVERT(bigint,1) ELSE 0 END) AS MovimientosSinCuenta,
           SUM(CASE WHEN l.Estado='CONTABILIZADO'
                     AND (cc.CodigoCuenta LIKE '1402%' OR cc.CodigoCuenta LIKE '1404%')
                    THEN CONVERT(bigint,1) ELSE 0 END) AS LineasCarteraContabilizadas,
           SUM(CASE WHEN l.Estado IN ('CONTABILIZADO','REVERSADO')
                     AND (cc.CodigoCuenta LIKE '1402%' OR cc.CodigoCuenta LIKE '1404%')
                     AND l.TipoMovimiento='DEBITO' THEN l.Monto
                    WHEN l.Estado IN ('CONTABILIZADO','REVERSADO')
                     AND (cc.CodigoCuenta LIKE '1402%' OR cc.CodigoCuenta LIKE '1404%')
                     AND l.TipoMovimiento='CREDITO' THEN -l.Monto
                    ELSE CONVERT(decimal(18,2),0) END) AS PrincipalNetoContabilizado
    FROM LineasMayor l
    LEFT JOIN Contabilidad.CuentasContables cc ON cc.IdCuentaContable=l.IdCuentaContable
    GROUP BY l.IdTransaccion
)
SELECT b.TipoRegistro,b.IdSolicitud,b.IdDesembolso,b.EstadoDesembolso,
       b.IdCreditoDesembolso,b.IdCreditoPorReferencia,b.IdCreditoEsperado,
       b.IdTransaccionDesembolso,b.MontoDesembolsado,b.MontoCredito,
       b.DesembolsosActivosSolicitud,b.UsosTransaccionOrigen,
       q.CantidadCuotas,q.CapitalCuotas,q.CuotasSinVinculo,q.CuotasConVinculoIncorrecto,
       COALESCE(m.Movimientos,0) AS MovimientosMayor,
       COALESCE(m.AsientosContabilizados,0) AS AsientosContabilizados,
       COALESCE(m.AsientosPendientes,0) AS AsientosPendientes,
       COALESCE(m.AsientosReversados,0) AS AsientosReversados,
       COALESCE(m.AsientosEspejo,0) AS AsientosEspejo,
       COALESCE(m.AsientosDescuadrados,0) AS AsientosDescuadrados,
       COALESCE(m.MovimientosSinAsiento,0) AS MovimientosSinAsiento,
       COALESCE(m.MovimientosSinCuenta,0) AS MovimientosSinCuenta,
       COALESCE(m.LineasCarteraContabilizadas,0) AS LineasCartera1402_1404,
       COALESCE(m.PrincipalNetoContabilizado,0) AS PrincipalNetoContabilizado,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.IdCreditoEsperado IS NULL THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS CreditoNoReconstruido,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.IdCreditoDesembolso IS NULL THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS DesembolsoSinVinculoIdCredito,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.IdCreditoDesembolso IS NOT NULL
                  AND b.IdCreditoDesembolso<>b.IdCreditoEsperado THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS VinculoDesembolsoCruzado,
       CASE WHEN b.TipoRegistro='CREDITO_SIN_DESEMBOLSO' THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS CreditoSinDesembolsoExitoso,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.EstadoDesembolso='DESEMBOLSADO'
                  AND b.DesembolsosActivosSolicitud<>1 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS DesembolsosActivosMultiples,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.IdTransaccionDesembolso IS NULL THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS FaltaTransaccionOrigen,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.UsosTransaccionOrigen>1 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS TransaccionOrigenDuplicada,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND COALESCE(q.CantidadCuotas,0)=0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS CuotasAusentes,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND q.CapitalCuotas<>b.MontoDesembolsado THEN CONVERT(bit,1)
            ELSE CONVERT(bit,0) END AS CapitalCuotasNoCuadra,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND COALESCE(q.CuotasSinVinculo,0)>0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS CuotasSinVinculoIdCredito,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND COALESCE(q.CuotasConVinculoIncorrecto,0)>0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS CuotasConVinculoCruzado,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND COALESCE(m.Movimientos,0)=0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS AsientoNoLocalizado,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND COALESCE(m.MovimientosSinAsiento,0)>0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS MovimientoSinCabecera,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.EstadoDesembolso='REVERSADO'
                  AND COALESCE(m.AsientosEspejo,0)=0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS ReversoSinAsientoEspejo,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND COALESCE(m.LineasCarteraContabilizadas,0)=0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS CarteraSinMapeo1402_1404,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.MontoDesembolsado IS NOT NULL
                  AND COALESCE(m.PrincipalNetoContabilizado,0) <>
                      CASE WHEN b.EstadoDesembolso='REVERSADO' THEN CONVERT(decimal(18,2),0) ELSE b.MontoDesembolsado END
                  THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS PrincipalMayorNoCuadra,
       CASE WHEN b.IdCreditoEsperado IS NOT NULL AND b.MontoCredito IS NOT NULL
                  AND b.MontoCredito<>b.MontoDesembolsado THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS MontoCreditoNoCuadra
FROM Base b
LEFT JOIN Cuotas q ON q.IdSolicitud=b.IdSolicitud
LEFT JOIN Mayor m ON m.IdTransaccion=b.IdTransaccionDesembolso
ORDER BY b.IdSolicitud,b.IdDesembolso;

-- Cuotas huérfanas o cruzadas que no se pueden asociar a un desembolso/credito
-- por solicitud; quedan separadas para que tampoco desaparezcan del diagnóstico.
SELECT q.IdSolicitud,q.IdCredito,q.Numero,q.CapitalOriginal,q.Estado,
       c.IdSolicitud AS SolicitudDelCreditoVinculado,
       cs.IdCredito AS IdCreditoEsperado,
       CASE WHEN q.IdCredito IS NULL THEN 'CUOTA_SIN_IDCREDITO'
            WHEN c.IdCredito IS NULL THEN 'CUOTA_IDCREDITO_INEXISTENTE'
            WHEN cs.IdCredito IS NULL THEN 'CUOTA_SOLICITUD_SIN_CREDITO'
            WHEN q.IdCredito<>cs.IdCredito THEN 'CUOTA_VINCULADA_A_OTRO_CREDITO'
            ELSE 'CUOTA_VINCULADA' END AS ResultadoVinculoCuota
FROM Credito.CreditoCuota q
LEFT JOIN Credito.Credito c ON c.IdCredito=q.IdCredito
LEFT JOIN Credito.Credito cs ON cs.IdSolicitud=q.IdSolicitud
WHERE q.IdCredito IS NULL OR c.IdCredito IS NULL
   OR cs.IdCredito IS NULL OR q.IdCredito<>cs.IdCredito
ORDER BY q.IdSolicitud,q.Numero;

-- Detalle de cartera 1402/1404 por solicitud, desembolso y cuenta, incluyendo
-- las líneas del espejo contable cuando la operación fue reversada.
;WITH Origen AS (
    SELECT d.IdDesembolso,d.IdSolicitud,d.Estado AS EstadoDesembolso,
           d.IdCredito,d.IdTransaccionDesembolso
    FROM Credito.CreditoDesembolso d
    WHERE d.Estado IN ('DESEMBOLSADO','REVERSADO')
), AsientosOrigen AS (
    SELECT o.IdDesembolso,o.IdSolicitud,o.EstadoDesembolso,o.IdCredito,
           o.IdTransaccionDesembolso,a.IdAsientoContable
    FROM Origen o
    JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=o.IdTransaccionDesembolso

    UNION

    SELECT DISTINCT o.IdDesembolso,o.IdSolicitud,o.EstadoDesembolso,o.IdCredito,
           o.IdTransaccionDesembolso,a.IdAsientoContable
    FROM Origen o
    JOIN Contabilidad.MovimientosContables m ON m.IdTransaccion=o.IdTransaccionDesembolso
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
), Lineas AS (
    SELECT o.IdDesembolso,o.IdSolicitud,o.EstadoDesembolso,o.IdCredito,
           o.IdTransaccionDesembolso,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,a.Estado AS EstadoAsiento
    FROM Origen o
    JOIN Contabilidad.MovimientosContables m ON m.IdTransaccion=o.IdTransaccionDesembolso
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
    UNION ALL
    SELECT ao.IdDesembolso,ao.IdSolicitud,ao.EstadoDesembolso,ao.IdCredito,
           ao.IdTransaccionDesembolso,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,a.Estado
    FROM AsientosOrigen ao
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=ao.IdAsientoContable
    LEFT JOIN Contabilidad.MovimientosContables m
      ON m.IdAsientoContable=ao.IdAsientoContable AND m.IdTransaccion IS NULL
    UNION ALL
    SELECT ao.IdDesembolso,ao.IdSolicitud,ao.EstadoDesembolso,ao.IdCredito,
           ao.IdTransaccionDesembolso,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,a.Estado
    FROM AsientosOrigen ao
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoReversion=ao.IdAsientoContable
    JOIN Contabilidad.MovimientosContables m ON m.IdAsientoContable=a.IdAsientoContable
)
SELECT l.IdSolicitud,l.IdDesembolso,l.EstadoDesembolso,l.IdCredito,
       l.IdTransaccionDesembolso,l.IdCuentaContable,c.CodigoCuenta,
       COUNT_BIG(*) AS Lineas,
       SUM(CASE WHEN l.EstadoAsiento IN ('CONTABILIZADO','REVERSADO') AND l.TipoMovimiento='DEBITO' THEN l.Monto
                WHEN l.EstadoAsiento IN ('CONTABILIZADO','REVERSADO') AND l.TipoMovimiento='CREDITO' THEN -l.Monto
                ELSE CONVERT(decimal(18,2),0) END) AS PrincipalNetoPorCuenta
FROM Lineas l
JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=l.IdCuentaContable
WHERE c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%'
GROUP BY l.IdSolicitud,l.IdDesembolso,l.EstadoDesembolso,l.IdCredito,
         l.IdTransaccionDesembolso,l.IdCuentaContable,c.CodigoCuenta
ORDER BY l.IdSolicitud,c.CodigoCuenta;
