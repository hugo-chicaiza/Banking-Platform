/* E4-08 (#386) · Tarea nocturna que compara los saldos contables con sus líneas, y los
   eventos de bitácora de la diferencia y de la corrección. Idempotente.
   Se aplica después de desplegar el backend que trae la tarea. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57918, 'Confirme SeguridadDB antes de registrar la verificación de saldos.', 1;

BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES
    ('CON_SALDO_DIFERENCIA', 'contabilidad', 'Sensible', 0),
    ('CON_SALDO_CORREGIDO', 'contabilidad', 'Sensible', 1)
) e(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento t WITH (UPDLOCK, HOLDLOCK)
    WHERE t.CodigoEvento = e.CodigoEvento
);

INSERT Sistema.Tarea (Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin, Estado)
SELECT v.Codigo, v.Descripcion, v.Modulo, v.Programacion, v.PermiteManual, v.VentanaEsperadaMin, v.Estado
FROM (VALUES
    ('CON_VERIFICAR_SALDOS', N'Compara el saldo guardado de cada cuenta contable con sus líneas',
     'Contabilidad', 'diaria', 1, 1500, 'A')
) v(Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin, Estado)
WHERE NOT EXISTS (
    SELECT 1 FROM Sistema.Tarea WITH (UPDLOCK, HOLDLOCK) WHERE Codigo = v.Codigo
);
COMMIT TRANSACTION;
