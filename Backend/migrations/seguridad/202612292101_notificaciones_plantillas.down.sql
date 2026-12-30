-- multientidad: una-vez
/* NOT-I02.2 (#841) · Retira la operación y los eventos; con historial se conservan inactivos. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 59100, N'Confirme la base destino.', 1;

BEGIN TRANSACTION;
UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'I' WHERE CodigoTransaccion = 'NOT-PLANTILLA';
DELETE FROM Seguridad.TransaccionesInterfaz
WHERE CodigoTransaccion = 'NOT-PLANTILLA'
  AND NOT EXISTS (SELECT 1 FROM Seguridad.SolicitudAprobacion WHERE CodigoTransaccion = 'NOT-PLANTILLA');
UPDATE Auditoria.TipoEvento SET Estado = 'I'
WHERE CodigoEvento IN ('NOT_PLANTILLA_CREADA', 'NOT_PLANTILLA_EDITADA', 'NOT_PLANTILLA_DESCARTADA',
                       'NOT_PLANTILLA_APROBADA', 'NOT_PREFERENCIAS_CONSULTADAS',
                       'NOT_PREFERENCIAS_EDITADAS', 'NOT_SUSCRIPCION_REGISTRADA');
DELETE t FROM Auditoria.TipoEvento AS t
WHERE t.CodigoEvento IN ('NOT_PLANTILLA_CREADA', 'NOT_PLANTILLA_EDITADA', 'NOT_PLANTILLA_DESCARTADA',
                         'NOT_PLANTILLA_APROBADA', 'NOT_PREFERENCIAS_CONSULTADAS',
                         'NOT_PREFERENCIAS_EDITADAS', 'NOT_SUSCRIPCION_REGISTRADA')
  AND NOT EXISTS (SELECT 1 FROM Auditoria.vw_Bitacora AS a
                  WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = t.CodigoEvento);
COMMIT TRANSACTION;
