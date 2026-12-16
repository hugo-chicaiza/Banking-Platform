/* Retira RET-EJECUTAR y su evento solo si nunca se usaron. Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57716,N'Falta confirmar la base destino de E7-16.',1;
BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Seguridad.SolicitudAprobacion WITH(UPDLOCK,HOLDLOCK) WHERE CodigoTransaccion='RET-EJECUTAR')
   OR EXISTS (SELECT 1 FROM Auditoria.Auditoria WITH(UPDLOCK,HOLDLOCK) WHERE CodigoEvento='CTA_RETENCION_EJECUTADA')
    THROW 57716,N'RET-EJECUTAR ya tiene solicitudes o auditoría: no se retira.',1;
DELETE FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='RET-EJECUTAR';
DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento='CTA_RETENCION_EJECUTADA';
COMMIT;
