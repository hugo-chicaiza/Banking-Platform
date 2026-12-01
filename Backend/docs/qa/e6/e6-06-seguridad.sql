-- Run in the matching isolated QA database. Replace all placeholders.
SET NOCOUNT ON;
DECLARE @solicitud bigint = 0, @trSolicitud varchar(64) = '', @trAprobacion varchar(64) = '';
SELECT IdSolicitud, CodigoTransaccion, IdAgencia, Estado, IdInternoSolicitante,
       IdInternoResolutor, FechaSolicitud, FechaResolucion
FROM Seguridad.SolicitudAprobacion WHERE IdSolicitud=@solicitud;
SELECT EstadoAnterior, EstadoNuevo, IdInterno, FechaEvento
FROM Seguridad.SolicitudAprobacionEvento WHERE IdSolicitud=@solicitud ORDER BY IdEvento;
SELECT e.IdEvento, e.CodigoEvento, a.IdCorrelacion, e.FechaHoraUTC
FROM Auditoria.EventoDetalle AS e JOIN Auditoria.Auditoria AS a ON a.AuditoriaID=e.AuditoriaID
WHERE a.IdCorrelacion IN (@trSolicitud,@trAprobacion);
