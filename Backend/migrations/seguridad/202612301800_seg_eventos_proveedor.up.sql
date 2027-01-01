-- multientidad: una-vez
/* NOT-L3.1 (#2185) · Lectura de los cambios de autenticación en el proveedor de identidad.
   Dos tipos de evento y la tarea que los lee (nace inactiva). No crea tablas. Se aplica
   antes de desplegar el backend. Repetible. Reversión: .down.sql (los conserva inactivos). */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 59110, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Seguridad.EventoPersonal', N'U') IS NULL
   OR OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
   OR OBJECT_ID(N'Sistema.Tarea', N'U') IS NULL
    THROW 59110, N'Se requieren SEG-I04 y los catálogos de SeguridadDB.', 1;

BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, 'seguridad', 'Seguridad', 1
FROM (VALUES ('SEG_AUTENTICACION_CAMBIADA'), ('SEG_ACCESO_INUSUAL')) e(CodigoEvento)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento t WITH (UPDLOCK, HOLDLOCK)
                  WHERE t.CodigoEvento = e.CodigoEvento);
UPDATE Auditoria.TipoEvento SET Estado = 'A'
WHERE CodigoEvento IN ('SEG_AUTENTICACION_CAMBIADA', 'SEG_ACCESO_INUSUAL') AND Estado = 'I';

INSERT Sistema.Tarea (Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin, Estado)
SELECT v.Codigo, v.Descripcion, 'Seguridad', 'cada 60 s', 1, 15, 'I'
FROM (VALUES ('SEG_EVENTOS_PROVEEDOR', N'Lee del proveedor de identidad los cambios de autenticación y accesos riesgosos'))
     v(Codigo, Descripcion)
WHERE NOT EXISTS (SELECT 1 FROM Sistema.Tarea t WITH (UPDLOCK, HOLDLOCK) WHERE t.Codigo = v.Codigo);
COMMIT TRANSACTION;
