-- Prevalidación de solo lectura. Ejecutar en una copia autorizada o en CooperativaDB.
-- El resultado no aplica reclasificaciones ni actualiza créditos.
SET NOCOUNT ON;

;WITH Desembolsos AS (
    SELECT d.IdSolicitud, COUNT_BIG(*) AS Cantidad,
           SUM(d.MontoDesembolsado) AS MontoDesembolsado,
           MIN(CAST(d.FechaDesembolso AS date)) AS FechaDesembolso
    FROM Credito.CreditoDesembolso d
    WHERE d.Estado='DESEMBOLSADO'
    GROUP BY d.IdSolicitud
), Cuotas AS (
    SELECT c.IdSolicitud, COUNT_BIG(*) AS Cantidad,
           SUM(c.CapitalOriginal) AS CapitalOriginal,
           SUM(c.CapitalOriginal-c.CapitalAbonado) AS CapitalPendiente,
           SUM(CASE WHEN c.Estado='VENCIDA' AND c.CapitalAbonado<c.CapitalOriginal THEN 1 ELSE 0 END) AS CuotasVencidas
    FROM Credito.CreditoCuota c
    GROUP BY c.IdSolicitud
)
SELECT s.IdSolicitud, d.Cantidad AS Desembolsos, s.Monto AS MontoAprobado,
       d.MontoDesembolsado, q.Cantidad AS Cuotas, q.CapitalOriginal,
       q.CapitalPendiente, q.CuotasVencidas, d.FechaDesembolso,
       CASE
           WHEN d.Cantidad<>1 THEN 'DESEMBOLSO_MULTIPLE'
           WHEN s.Estado<>'DESEMBOLSADA' THEN 'ESTADO_INCONSISTENTE'
           WHEN s.IdSubProducto IS NULL THEN 'SUBPRODUCTO_FALTANTE'
           WHEN d.MontoDesembolsado<>s.Monto THEN 'PRINCIPAL_INCONSISTENTE'
           WHEN q.Cantidad IS NULL THEN 'CUOTAS_FALTANTES'
           WHEN q.CapitalOriginal<>d.MontoDesembolsado THEN 'PLAN_INCONSISTENTE'
           ELSE 'VERIFICAR_AUXILIARES'
       END AS Resultado
FROM Desembolsos d
JOIN Credito.CreditoSolicitud s ON s.IdSolicitud=d.IdSolicitud
LEFT JOIN Cuotas q ON q.IdSolicitud=s.IdSolicitud
ORDER BY s.IdSolicitud;
