-- SeguridadDB aislada. Sujetos de GET /api/v1/auth/me, conservados solo en QA.
SET NOCOUNT ON;
DECLARE @asesor varchar(64) = '', @supervisor varchar(64) = '';
SELECT UsuarioID, Estado
FROM Organizacion.Usuarios
WHERE KeyUsuario IN (NULLIF(@asesor, ''), NULLIF(@supervisor, ''));
SELECT Codigo, Estado, PermiteManual, Programacion
FROM Sistema.Tarea WHERE Codigo IN ('CLI_MAYORIA_EDAD','APR_AUD_RELEVO');
SELECT Codigo, InicioUTC, FinUTC, Resultado, Procesados, Modificados, CodigoError
FROM Sistema.TareaEjecucion
WHERE Codigo IN ('CLI_MAYORIA_EDAD','APR_AUD_RELEVO')
  AND InicioUTC >= DATEADD(day, -2, SYSUTCDATETIME())
ORDER BY InicioUTC DESC;
SELECT CodigoEvento, Estado, EnTransaccion
FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('CTA_APERTURA','CTA_ANULACION','CTA_CAMBIO_SUBPRODUCTO');
