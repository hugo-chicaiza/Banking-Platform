-- multientidad: una-vez
/* #845 · Eventos de las operaciones por confirmar y tarea que vence su plazo. Se aplica
   antes de desplegar el backend, junto con 202612291600 y 202612291601. Nace inactiva: un ADMIN
   la activa desde el monitor antes de encender la función. */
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
    ('TRX_INUSUAL_RETENIDA', 'transacciones', 'Sensible', 1),
    ('TRX_INUSUAL_CONFIRMADA', 'transacciones', 'Sensible', 1),
    ('TRX_INUSUAL_RECHAZADA', 'transacciones', 'Sensible', 1),
    ('TRX_INUSUAL_EXPIRADA', 'transacciones', 'Sensible', 1),
    ('TRX_INUSUAL_FALLIDA', 'transacciones', 'Sensible', 1)
) e(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento t WITH (UPDLOCK, HOLDLOCK)
                  WHERE t.CodigoEvento = e.CodigoEvento);
-- La reversa conserva inactivo lo que tiene historial.
UPDATE Auditoria.TipoEvento SET Estado = 'A'
WHERE CodigoEvento IN ('TRX_INUSUAL_RETENIDA', 'TRX_INUSUAL_CONFIRMADA', 'TRX_INUSUAL_RECHAZADA',
                       'TRX_INUSUAL_EXPIRADA', 'TRX_INUSUAL_FALLIDA') AND Estado = 'I';

INSERT Sistema.Tarea (Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin, Estado)
SELECT v.Codigo, v.Descripcion, v.Modulo, v.Programacion, v.PermiteManual, v.VentanaEsperadaMin, 'I'
FROM (VALUES
    ('TRX_VENCER_INUSUALES', N'Vence las operaciones que el cliente no confirmó y libera su saldo',
     'Transacciones', 'cada 60 s', 1, 15)
) v(Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin)
WHERE NOT EXISTS (SELECT 1 FROM Sistema.Tarea t WITH (UPDLOCK, HOLDLOCK) WHERE t.Codigo = v.Codigo);
COMMIT TRANSACTION;
