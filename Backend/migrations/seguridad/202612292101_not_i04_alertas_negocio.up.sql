-- multientidad: una-vez
/* NOT-I04.1 y NOT-I04.2 (#848, #849) · Eventos, operación con segunda persona y tarea de las alertas de negocio.
   Repetible. Va después de 202612292100 de CooperativaDB: la tarea nace activa, pero sin
   reglas activas no crea nada. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL OR OBJECT_ID(N'Sistema.Tarea', N'U') IS NULL
   OR OBJECT_ID(N'Seguridad.TransaccionesInterfaz', N'U') IS NULL
    THROW 57953, N'Se requieren los catalogos de SeguridadDB.', 1;

BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES
    ('NOT_REGLA_NEGOCIO_ACTUALIZADA', 'notificaciones', 'Seguridad', 1),
    ('NOT_ALERTA_NEGOCIO_ACTUALIZADA', 'notificaciones', 'Informativo', 1)
) e(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento t WITH (UPDLOCK, HOLDLOCK)
                  WHERE t.CodigoEvento = e.CodigoEvento);

INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion, PermisoAprobacion, EsSensible, Estado)
SELECT 'NOT-REGLA-NEGOCIO', N'Cambiar reglas de alertas de negocio', 'Notificaciones', 'cooperativa',
       N'["ADMIN"]', 'parametros:aprobar', 1, 'A'
WHERE NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
                  WHERE CodigoTransaccion = 'NOT-REGLA-NEGOCIO');

INSERT Sistema.Tarea (Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin, Estado)
SELECT v.Codigo, v.Descripcion, v.Modulo, v.Programacion, v.PermiteManual, v.VentanaEsperadaMin, 'A'
FROM (VALUES
    ('NOT_EVALUAR_REGLAS', N'Evalúa las reglas de alertas de negocio', 'Notificaciones', 'cada 300 s', 1, 15)
) v(Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin)
WHERE NOT EXISTS (SELECT 1 FROM Sistema.Tarea t WITH (UPDLOCK, HOLDLOCK) WHERE t.Codigo = v.Codigo);

-- La reversa conserva inactivo lo que tiene historial.
UPDATE Auditoria.TipoEvento SET Estado = 'A'
WHERE CodigoEvento IN ('NOT_REGLA_NEGOCIO_ACTUALIZADA', 'NOT_ALERTA_NEGOCIO_ACTUALIZADA')
  AND Estado = 'I';
UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'A'
WHERE CodigoTransaccion = 'NOT-REGLA-NEGOCIO' AND Estado = 'I';
UPDATE Sistema.Tarea SET Estado = 'A' WHERE Codigo = 'NOT_EVALUAR_REGLAS' AND Estado = 'I';
COMMIT TRANSACTION;
