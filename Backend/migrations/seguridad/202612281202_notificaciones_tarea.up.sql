-- multientidad: una-vez
/* NOT-I01.2 (#837) · Tarea que despacha los avisos pendientes y evento de consulta de un
   envío. Se aplica después de desplegar el backend que trae la tarea. Nace inactiva: el envío
   inmediato no depende de ella y un ADMIN la activa desde el monitor de tareas. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL OR OBJECT_ID(N'Sistema.Tarea', N'U') IS NULL
    THROW 57953, N'Se requieren los catalogos de SeguridadDB.', 1;

BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES
    ('NOT_ENVIO_CONSULTADO', 'notificaciones', 'Sensible', 0)
) e(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento t WITH (UPDLOCK, HOLDLOCK)
                  WHERE t.CodigoEvento = e.CodigoEvento);
-- La reversa conserva inactivo lo que tiene historial.
UPDATE Auditoria.TipoEvento SET Estado = 'A'
WHERE CodigoEvento = 'NOT_ENVIO_CONSULTADO' AND Estado = 'I';

INSERT Sistema.Tarea (Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin, Estado)
SELECT v.Codigo, v.Descripcion, v.Modulo, v.Programacion, v.PermiteManual, v.VentanaEsperadaMin, 'I'
FROM (VALUES
    ('NOT_DESPACHAR', N'Envía los avisos pendientes por sus canales', 'Notificaciones', 'cada 60 s', 1, 15)
) v(Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin)
WHERE NOT EXISTS (SELECT 1 FROM Sistema.Tarea t WITH (UPDLOCK, HOLDLOCK) WHERE t.Codigo = v.Codigo);
COMMIT TRANSACTION;
