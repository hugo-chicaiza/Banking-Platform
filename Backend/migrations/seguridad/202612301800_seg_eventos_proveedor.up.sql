-- multientidad: por-entidad
/* NOT-L3.1 (#2185) · Lectura de los eventos de acceso del proveedor de identidad.
   Dos tipos de evento, la tarea que los lee (nace inactiva) y una regla de alerta por
   usuario. No crea tablas. Se aplica antes de desplegar el backend. Repetible.
   Reversión: .down.sql (lo que tiene historial se conserva inactivo). */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 59110, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Seguridad.EventoPersonal', N'U') IS NULL
   OR OBJECT_ID(N'Auditoria.ReglaAlerta', N'U') IS NULL
   OR OBJECT_ID(N'Sistema.Tarea', N'U') IS NULL
    THROW 59110, N'Se requieren SEG-I04 y las alertas de E8-09.', 1;
DECLARE @entidad smallint = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'));
IF @entidad IS NULL OR @entidad < 1 THROW 59110, N'Falta la entidad de la migración.', 1;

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
FROM (VALUES ('SEG_EVENTOS_PROVEEDOR', N'Lee del proveedor de identidad los cambios e intentos de acceso y los avisa'))
     v(Codigo, Descripcion)
WHERE NOT EXISTS (SELECT 1 FROM Sistema.Tarea t WITH (UPDLOCK, HOLDLOCK) WHERE t.Codigo = v.Codigo);

INSERT Auditoria.ReglaAlerta
    (IdEntidad, Codigo, Nombre, Descripcion, CodigoEvento, FiltroResultado, FiltroTexto,
     CantidadMinima, VentanaMinutos, AgruparPor, Estado)
SELECT @entidad, 'LOGIN_FALLIDO_USUARIO', N'Inicios de sesión fallidos de un usuario',
       N'Detecta intentos repetidos de inicio de sesión fallidos sobre la misma cuenta, desde cualquier origen.',
       'LOGIN', 'Fallido', NULL, 3, 15, 'Usuario', 'A'
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.ReglaAlerta WITH (UPDLOCK, HOLDLOCK)
                  WHERE IdEntidad = @entidad AND Codigo = 'LOGIN_FALLIDO_USUARIO');
-- La reversa la conserva inactiva si ya generó alertas.
UPDATE Auditoria.ReglaAlerta SET Estado = 'A'
WHERE IdEntidad = @entidad AND Codigo = 'LOGIN_FALLIDO_USUARIO' AND Estado = 'I';
COMMIT TRANSACTION;
