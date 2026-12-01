-- Run in the matching isolated QA database. Replace all placeholders.
SET NOCOUNT ON;
DECLARE @apertura varchar(64) = '', @anulacion varchar(64) = '';
SELECT e.IdEvento, e.CodigoEvento, a.IdCorrelacion, e.FechaHoraUTC
FROM Auditoria.EventoDetalle AS e
JOIN Auditoria.Auditoria AS a ON a.AuditoriaID=e.AuditoriaID
WHERE e.CodigoEvento IN ('CTA_APERTURA','CTA_ANULACION')
  AND a.IdCorrelacion IN (@apertura,@anulacion);
