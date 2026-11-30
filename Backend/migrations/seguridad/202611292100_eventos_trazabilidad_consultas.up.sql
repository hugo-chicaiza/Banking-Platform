/* Trazabilidad (2026-11-29): auditoría con traceId de las consultas de clientes, usuarios
   del sistema y accesos (funciones, roles, permisos y pestañas), y del alta de clientes.
   Productos y catálogos dejan su traza en el log (app/core/api/trazas.py). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57614, 'Confirme la base de seguridad (eventos de trazabilidad).', 1;

BEGIN TRANSACTION;
DECLARE @eventos TABLE (CodigoEvento varchar(100), Modulo varchar(30), Severidad varchar(12));
INSERT @eventos VALUES
    ('CLI_CONSULTADO', 'clientes', 'Informativo'),
    ('CLI_REGISTRADO', 'clientes', 'Sensible'),
    ('USR_CONSULTADO', 'seguridad', 'Informativo'),
    ('SEG_CONSULTADO', 'seguridad', 'Informativo');

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, 0
FROM @eventos AS e
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento AS t WITH (UPDLOCK, HOLDLOCK)
                  WHERE t.CodigoEvento = e.CodigoEvento);

IF EXISTS (SELECT 1 FROM @eventos AS e
           WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento AS t
                             WHERE t.CodigoEvento = e.CodigoEvento AND t.Modulo = e.Modulo
                               AND t.Severidad = e.Severidad AND t.EnTransaccion = 0 AND t.Estado = 'A'))
    THROW 57614, 'Los eventos de trazabilidad existen con otra definición.', 1;
COMMIT TRANSACTION;
