-- Solo lectura. Requiere el esquema E9-08 y los objetos del mayor contable.
-- Vincula el auxiliar histórico mediante la transacción del desembolso, nunca por un saldo global.
SET NOCOUNT ON;
;WITH Origen AS (
    SELECT d.IdSolicitud, d.IdDesembolso, d.IdTransaccionDesembolso,
           c.IdCredito, c.CapitalPendiente
    FROM Credito.CreditoDesembolso d
    LEFT JOIN Credito.Credito c ON c.IdSolicitud=d.IdSolicitud
    WHERE d.Estado='DESEMBOLSADO' AND d.IdCredito IS NULL
), Mayor AS (
    SELECT o.IdDesembolso, m.IdCuentaContable,
           SUM(CASE WHEN m.TipoMovimiento='DEBITO' THEN m.Monto ELSE -m.Monto END) AS PrincipalRegistrado
    FROM Origen o
    JOIN Contabilidad.MovimientosContables m ON m.IdTransaccion=o.IdTransaccionDesembolso
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
    JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
    WHERE a.Estado='CONTABILIZADO' AND (c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%')
    GROUP BY o.IdDesembolso,m.IdCuentaContable
), Auxiliares AS (
    SELECT IdDesembolso, COUNT(*) AS Auxiliares,
           SUM(PrincipalRegistrado) AS PrincipalRegistrado
    FROM Mayor WHERE PrincipalRegistrado<>0 GROUP BY IdDesembolso
)
SELECT o.IdSolicitud,o.IdCredito,o.IdDesembolso,o.IdTransaccionDesembolso,
       o.CapitalPendiente,m.IdCuentaContable,c.CodigoCuenta,m.PrincipalRegistrado,
       aux.PrincipalRegistrado AS PrincipalEnMayor,
       CASE WHEN o.IdCredito IS NULL THEN 'CREDITO_SIN_RECONSTRUIR'
            WHEN aux.Auxiliares IS NULL THEN 'ASIENTO_LEGADO_NO_LOCALIZADO'
            WHEN aux.PrincipalRegistrado<o.CapitalPendiente THEN 'PRINCIPAL_NO_CUBIERTO'
            ELSE 'REVISAR_PAGOS_Y_MAPEO_DE_BANDAS'
       END AS Resultado
FROM Origen o
LEFT JOIN Auxiliares aux ON aux.IdDesembolso=o.IdDesembolso
LEFT JOIN Mayor m ON m.IdDesembolso=o.IdDesembolso
LEFT JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
ORDER BY o.IdSolicitud,c.CodigoCuenta;
