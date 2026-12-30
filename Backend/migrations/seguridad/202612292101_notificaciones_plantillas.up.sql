-- multientidad: una-vez
/* NOT-I02.2 (#841) · Aprobación de plantillas por la cola E0-08 y eventos de bitácora.
   Repetible. Reversión: .down.sql (con historial, los conserva inactivos). */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 59100, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
   OR OBJECT_ID(N'Seguridad.TransaccionesInterfaz', N'U') IS NULL
    THROW 59100, N'Se requieren los catalogos de SeguridadDB.', 1;

BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES
    ('NOT_PLANTILLA_CREADA', 'notificaciones', 'Sensible', 1),
    ('NOT_PLANTILLA_EDITADA', 'notificaciones', 'Sensible', 1),
    ('NOT_PLANTILLA_DESCARTADA', 'notificaciones', 'Sensible', 1),
    ('NOT_PLANTILLA_APROBADA', 'notificaciones', 'Sensible', 1),
    ('NOT_PREFERENCIAS_CONSULTADAS', 'notificaciones', 'Informativo', 0),
    ('NOT_PREFERENCIAS_EDITADAS', 'notificaciones', 'Sensible', 1),
    ('NOT_SUSCRIPCION_REGISTRADA', 'notificaciones', 'Sensible', 1)
) e(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento t WITH (UPDLOCK, HOLDLOCK)
                  WHERE t.CodigoEvento = e.CodigoEvento);
UPDATE Auditoria.TipoEvento SET Estado = 'A'
WHERE Estado = 'I'
  AND (CodigoEvento LIKE 'NOT[_]PLANTILLA[_]%' OR CodigoEvento LIKE 'NOT[_]PREFERENCIAS[_]%'
       OR CodigoEvento = 'NOT_SUSCRIPCION_REGISTRADA');

IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
               WHERE CodigoTransaccion = 'NOT-PLANTILLA')
    INSERT Seguridad.TransaccionesInterfaz
        (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion, PermisoAprobacion, EsSensible, Estado)
    VALUES ('NOT-PLANTILLA', N'Aprobar una plantilla de avisos', 'Notificaciones', 'cooperativa',
            N'["ADMIN","SUPERVISOR"]', 'notificaciones:aprobar', 1, 'A');
UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'A'
WHERE CodigoTransaccion = 'NOT-PLANTILLA' AND Estado <> 'A';
COMMIT TRANSACTION;
