-- Solo lectura y compatible con el esquema previo a E9-08.
-- Ejecutar en CooperativaDB antes de cualquier migración E9.
SET NOCOUNT ON;
IF DB_NAME() <> N'CooperativaDB'
    THROW 57734, 'Ejecute el diagnóstico legado en CooperativaDB.', 1;
IF OBJECT_ID(N'Credito.CreditoDesembolso', N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoCuota', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.MovimientosContables', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.AsientoContable', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.CuentasContables', N'U') IS NULL
    THROW 57735, 'Faltan tablas legadas de crédito o del mayor contable.', 1;

;WITH Desembolsos AS (
    SELECT d.IdDesembolso,d.IdSolicitud,d.Estado AS EstadoDesembolso,
           d.IdTransaccionDesembolso,d.MontoDesembolsado,
           SUM(CASE WHEN d.Estado='DESEMBOLSADO' THEN CONVERT(bigint,1) ELSE 0 END)
             OVER (PARTITION BY d.IdSolicitud) AS DesembolsosActivosSolicitud,
           CASE WHEN d.IdTransaccionDesembolso IS NULL THEN CONVERT(bigint,0)
                ELSE COUNT_BIG(*) OVER (PARTITION BY d.IdTransaccionDesembolso) END AS UsosTransaccionOrigen
    FROM Credito.CreditoDesembolso d
    WHERE d.Estado IN ('DESEMBOLSADO','REVERSADO')
), Cuotas AS (
    SELECT q.IdSolicitud,COUNT_BIG(*) AS CantidadCuotas,
           SUM(q.CapitalOriginal) AS CapitalCuotas,
           SUM(q.CapitalOriginal-q.CapitalAbonado) AS CapitalPendiente,
           SUM(CASE WHEN q.Estado='VENCIDA' AND q.CapitalAbonado<q.CapitalOriginal
                    THEN CONVERT(bigint,1) ELSE 0 END) AS CuotasVencidas
    FROM Credito.CreditoCuota q
    GROUP BY q.IdSolicitud
), Transacciones AS (
    SELECT DISTINCT IdTransaccionDesembolso AS IdTransaccion
    FROM Desembolsos WHERE IdTransaccionDesembolso IS NOT NULL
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
    SELECT t.IdTransaccion,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,m.IdAsientoContable,
           a.IdAsientoContable AS IdAsientoEncontrado,
           a.Estado,a.IdAsientoReversion,a.TotalDebito,a.TotalCredito
    FROM Transacciones t
    LEFT JOIN Contabilidad.MovimientosContables m ON m.IdTransaccion=t.IdTransaccion
    LEFT JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
    UNION ALL
    SELECT o.IdTransaccion,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,m.IdAsientoContable,a.IdAsientoContable,
           a.Estado,a.IdAsientoReversion,a.TotalDebito,a.TotalCredito
    FROM AsientosOrigen o
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=o.IdAsientoContable
    LEFT JOIN Contabilidad.MovimientosContables m
      ON m.IdAsientoContable=o.IdAsientoContable AND m.IdTransaccion IS NULL
    UNION ALL
    SELECT o.IdTransaccion,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,m.IdAsientoContable,a.IdAsientoContable,
           a.Estado,a.IdAsientoReversion,a.TotalDebito,a.TotalCredito
    FROM AsientosOrigen o
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoReversion=o.IdAsientoContable
    JOIN Contabilidad.MovimientosContables m ON m.IdAsientoContable=a.IdAsientoContable
), Mayor AS (
    SELECT l.IdTransaccion,COUNT_BIG(l.IdMovimientoContable) AS Movimientos,
           COUNT(DISTINCT CASE WHEN l.Estado='CONTABILIZADO' THEN l.IdAsientoContable END) AS AsientosContabilizados,
           COUNT(DISTINCT CASE WHEN l.Estado NOT IN ('CONTABILIZADO','REVERSADO') THEN l.IdAsientoContable END) AS AsientosPendientes,
           COUNT(DISTINCT CASE WHEN l.Estado='REVERSADO' THEN l.IdAsientoContable END) AS AsientosReversados,
           COUNT(DISTINCT CASE WHEN l.IdAsientoReversion IS NOT NULL THEN l.IdAsientoContable END) AS AsientosEspejo,
           COUNT(DISTINCT CASE WHEN l.TotalDebito<>l.TotalCredito THEN l.IdAsientoContable END) AS AsientosDescuadrados,
           SUM(CASE WHEN l.IdMovimientoContable IS NOT NULL AND l.IdAsientoEncontrado IS NULL
                    THEN CONVERT(bigint,1) ELSE 0 END) AS MovimientosSinAsiento,
           SUM(CASE WHEN l.Estado IN ('CONTABILIZADO','REVERSADO')
                     AND (c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%')
                     AND l.TipoMovimiento='DEBITO' THEN l.Monto
                    WHEN l.Estado IN ('CONTABILIZADO','REVERSADO')
                     AND (c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%')
                     AND l.TipoMovimiento='CREDITO' THEN -l.Monto
                    ELSE CONVERT(decimal(18,2),0) END) AS PrincipalNetoContabilizado
    FROM LineasMayor l
    LEFT JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=l.IdCuentaContable
    GROUP BY l.IdTransaccion
)
SELECT d.IdSolicitud,d.IdDesembolso,d.EstadoDesembolso,d.IdTransaccionDesembolso,
       d.MontoDesembolsado,d.DesembolsosActivosSolicitud,d.UsosTransaccionOrigen,
       q.CantidadCuotas,q.CapitalCuotas,q.CapitalPendiente,q.CuotasVencidas,
       COALESCE(m.Movimientos,0) AS MovimientosMayor,
       COALESCE(m.AsientosContabilizados,0) AS AsientosContabilizados,
       COALESCE(m.AsientosPendientes,0) AS AsientosPendientes,
       COALESCE(m.AsientosReversados,0) AS AsientosReversados,
       COALESCE(m.AsientosEspejo,0) AS AsientosEspejo,
       COALESCE(m.AsientosDescuadrados,0) AS AsientosDescuadrados,
       COALESCE(m.MovimientosSinAsiento,0) AS MovimientosSinAsiento,
       COALESCE(m.PrincipalNetoContabilizado,0) AS PrincipalNetoContabilizado,
       CASE WHEN d.IdTransaccionDesembolso IS NULL THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS FaltaTransaccionOrigen,
       CASE WHEN COALESCE(m.Movimientos,0)=0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS AsientoNoLocalizado,
       CASE WHEN d.EstadoDesembolso='REVERSADO' AND COALESCE(m.AsientosEspejo,0)=0
            THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS ReversoSinAsientoEspejo,
       CASE WHEN COALESCE(q.CantidadCuotas,0)=0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS CuotasAusentes,
       CASE WHEN q.CapitalCuotas<>d.MontoDesembolsado THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS CapitalCuotasNoCuadra,
       CASE WHEN d.EstadoDesembolso='DESEMBOLSADO'
                  AND COALESCE(m.PrincipalNetoContabilizado,0)<>d.MontoDesembolsado THEN CONVERT(bit,1)
            WHEN d.EstadoDesembolso='REVERSADO'
                  AND COALESCE(m.PrincipalNetoContabilizado,0)<>0 THEN CONVERT(bit,1)
            ELSE CONVERT(bit,0) END AS PrincipalMayorNoCuadra
FROM Desembolsos d
LEFT JOIN Cuotas q ON q.IdSolicitud=d.IdSolicitud
LEFT JOIN Mayor m ON m.IdTransaccion=d.IdTransaccionDesembolso
ORDER BY d.IdSolicitud,d.IdDesembolso;

-- Detalle por cuenta de cartera para todas las operaciones activas/reversadas.
;WITH Origen AS (
    SELECT d.IdDesembolso,d.IdSolicitud,d.Estado AS EstadoDesembolso,
           d.IdTransaccionDesembolso
    FROM Credito.CreditoDesembolso d
    WHERE d.Estado IN ('DESEMBOLSADO','REVERSADO')
), AsientosOrigen AS (
    SELECT o.IdDesembolso,o.IdSolicitud,o.EstadoDesembolso,o.IdTransaccionDesembolso,a.IdAsientoContable
    FROM Origen o
    JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=o.IdTransaccionDesembolso
    UNION
    SELECT DISTINCT o.IdDesembolso,o.IdSolicitud,o.EstadoDesembolso,o.IdTransaccionDesembolso,a.IdAsientoContable
    FROM Origen o
    JOIN Contabilidad.MovimientosContables m ON m.IdTransaccion=o.IdTransaccionDesembolso
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
), Lineas AS (
    SELECT o.IdDesembolso,o.IdSolicitud,o.EstadoDesembolso,o.IdTransaccionDesembolso,
           m.IdCuentaContable,m.TipoMovimiento,m.Monto,a.Estado AS EstadoAsiento
    FROM Origen o
    JOIN Contabilidad.MovimientosContables m ON m.IdTransaccion=o.IdTransaccionDesembolso
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
    UNION ALL
    SELECT ao.IdDesembolso,ao.IdSolicitud,ao.EstadoDesembolso,ao.IdTransaccionDesembolso,
           m.IdCuentaContable,m.TipoMovimiento,m.Monto,a.Estado
    FROM AsientosOrigen ao
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=ao.IdAsientoContable
    LEFT JOIN Contabilidad.MovimientosContables m
      ON m.IdAsientoContable=ao.IdAsientoContable AND m.IdTransaccion IS NULL
    UNION ALL
    SELECT ao.IdDesembolso,ao.IdSolicitud,ao.EstadoDesembolso,ao.IdTransaccionDesembolso,
           m.IdCuentaContable,m.TipoMovimiento,m.Monto,a.Estado
    FROM AsientosOrigen ao
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoReversion=ao.IdAsientoContable
    JOIN Contabilidad.MovimientosContables m ON m.IdAsientoContable=a.IdAsientoContable
)
SELECT l.IdSolicitud,l.IdDesembolso,l.EstadoDesembolso,l.IdTransaccionDesembolso,
       c.IdCuentaContable,c.CodigoCuenta,
       SUM(CASE WHEN l.EstadoAsiento IN ('CONTABILIZADO','REVERSADO') AND l.TipoMovimiento='DEBITO' THEN l.Monto
                WHEN l.EstadoAsiento IN ('CONTABILIZADO','REVERSADO') AND l.TipoMovimiento='CREDITO' THEN -l.Monto
                ELSE CONVERT(decimal(18,2),0) END) AS PrincipalNetoPorCuenta
FROM Lineas l
JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=l.IdCuentaContable
WHERE c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%'
GROUP BY l.IdSolicitud,l.IdDesembolso,l.EstadoDesembolso,l.IdTransaccionDesembolso,
         c.IdCuentaContable,c.CodigoCuenta
ORDER BY l.IdSolicitud,c.CodigoCuenta;
