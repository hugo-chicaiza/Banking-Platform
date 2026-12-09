SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57728, 'Confirme SeguridadDB para E7-08.', 1;
BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Seguridad.SolicitudAprobacion WHERE CodigoTransaccion='TRX-REVERSAR')
 OR EXISTS (SELECT 1 FROM Auditoria.Auditoria WHERE CodigoEvento IN ('TRX_REVERSO_SOLICITADO','TRX_REVERSO_APLICADO'))
 OR EXISTS (SELECT 1 FROM Auditoria.EventoPendiente WHERE CodigoEvento IN ('TRX_REVERSO_SOLICITADO','TRX_REVERSO_APLICADO'))
 OR EXISTS (SELECT 1 FROM Auditoria.AuditoriaArchivo WHERE CodigoEvento IN ('TRX_REVERSO_SOLICITADO','TRX_REVERSO_APLICADO'))
    THROW 57728, 'Existe evidencia de reversos y debe conservarse.', 1;
DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento IN ('TRX_REVERSO_SOLICITADO','TRX_REVERSO_APLICADO');
DELETE FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='TRX-REVERSAR'
  AND PermisoAprobacion='trx-aprobar-reverso';
COMMIT TRANSACTION;
