-- Solo lectura, compatible con el esquema previo a E9-08.
-- Ejecutar en CooperativaDB antes de cualquier migración E9.
SET NOCOUNT ON;
IF DB_NAME() <> N'CooperativaDB'
    THROW 57734, 'Ejecute el diagnóstico legado en CooperativaDB.', 1;
IF OBJECT_ID(N'Credito.CreditoDesembolso', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.MovimientosContables', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.AsientoContable', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.CuentasContables', N'U') IS NULL
    THROW 57735, 'Faltan tablas legadas de crédito o del mayor contable.', 1;

-- Fotografía previa de asientos ligados a cada operación. La consulta completa
-- de bandas, referencias IdCredito y espejos de reverso se ejecuta después de
-- crear el esquema base, con conciliar_auxiliares_historicos.sql.
SELECT d.IdSolicitud,d.IdDesembolso,d.Estado AS EstadoDesembolso,
       d.IdTransaccionDesembolso,d.MontoDesembolsado,
       COUNT_BIG(m.IdMovimientoContable) AS MovimientosOrigen,
       COUNT(DISTINCT a.IdAsientoContable) AS AsientosOrigen,
       COUNT(DISTINCT CASE WHEN a.Estado NOT IN ('CONTABILIZADO','REVERSADO')
                           THEN a.IdAsientoContable END) AS AsientosPendientes,
       COUNT(DISTINCT CASE WHEN a.TotalDebito<>a.TotalCredito
                           THEN a.IdAsientoContable END) AS AsientosDescuadrados,
       SUM(CASE WHEN a.Estado='CONTABILIZADO'
                 AND (c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%')
                 AND m.TipoMovimiento='DEBITO' THEN m.Monto
                WHEN a.Estado='CONTABILIZADO'
                 AND (c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%')
                 AND m.TipoMovimiento='CREDITO' THEN -m.Monto
                ELSE CONVERT(decimal(18,2),0) END) AS PrincipalRegistradoEnOrigen,
       CASE WHEN d.IdTransaccionDesembolso IS NULL THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS FaltaTransaccionOrigen,
       CASE WHEN COUNT_BIG(m.IdMovimientoContable)=0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS MovimientosNoLocalizados,
       CASE WHEN d.Estado<>'DESEMBOLSADO' THEN CONVERT(bit,NULL)
            WHEN SUM(CASE WHEN a.Estado='CONTABILIZADO'
                           AND (c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%')
                          THEN CONVERT(bigint,1) ELSE 0 END)=0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS SinCuentaCartera1402_1404,
       CASE WHEN d.Estado='REVERSADO' THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS ReversadoRequiereConciliacionCompleta,
       CASE WHEN d.Estado='DESEMBOLSADO'
                 AND COALESCE(SUM(CASE WHEN a.Estado='CONTABILIZADO'
                                        AND (c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%')
                                        AND m.TipoMovimiento='DEBITO' THEN m.Monto
                                       WHEN a.Estado='CONTABILIZADO'
                                        AND (c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%')
                                        AND m.TipoMovimiento='CREDITO' THEN -m.Monto
                                       ELSE CONVERT(decimal(18,2),0) END),0)<>d.MontoDesembolsado
            THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS PrincipalNoCuadra
FROM Credito.CreditoDesembolso d
LEFT JOIN Contabilidad.MovimientosContables m ON m.IdTransaccion=d.IdTransaccionDesembolso
LEFT JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
LEFT JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
WHERE d.Estado IN ('DESEMBOLSADO','REVERSADO')
GROUP BY d.IdSolicitud,d.IdDesembolso,d.Estado,d.IdTransaccionDesembolso,d.MontoDesembolsado
ORDER BY d.IdSolicitud,d.IdDesembolso;
