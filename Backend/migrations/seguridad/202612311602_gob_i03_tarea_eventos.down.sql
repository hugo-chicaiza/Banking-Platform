-- multientidad: una-vez
/* GOB-I03 · Desactiva la tarea, la operación y los eventos. No borra nada: con el aislamiento
   activo no se ve el historial de las demás entidades. Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme la base destino de GOB-I03.', 1;

BEGIN TRANSACTION;
UPDATE Sistema.Tarea SET Estado = 'I' WHERE Codigo = 'CTA_APORTE_AUTOMATICO';
UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'I' WHERE CodigoTransaccion = 'CTA-REVERSAR-APORTE';
UPDATE Auditoria.TipoEvento SET Estado = 'I'
WHERE CodigoEvento IN ('CTA_APORTE_AUTORIZACION', 'CTA_APORTE_VERIFICACION', 'CTA_APORTE_SUSPENSION',
                       'CTA_APORTE_AUTOMATICO', 'CTA_APORTE_NO_COBRADO', 'CTA_APORTE_REVERSADO');
COMMIT TRANSACTION;
