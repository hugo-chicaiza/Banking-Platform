SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57531, 'Falta confirmar la base destino de E9-01.', 1;
IF EXISTS (SELECT 1 FROM Seguridad.SolicitudAprobacion WHERE CodigoTransaccion='CRE-CONFIGURACION')
    THROW 57531, 'Hay solicitudes de configuración que se deben conservar.', 1;
BEGIN TRANSACTION;
DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento='CRE_CONFIGURACION_PROGRAMADA';
DELETE FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='CRE-CONFIGURACION';
COMMIT TRANSACTION;
