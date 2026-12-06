SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57726, 'Confirme SeguridadDB antes de registrar los eventos de E4-01.', 1;

BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES
    ('CON_ASIENTO_AUTOMATICO', 'contabilidad', 'Sensible', 1),
    ('CON_CONTROL_DESCUADRE', 'contabilidad', 'Sensible', 0)
) e(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento t WITH (UPDLOCK, HOLDLOCK)
    WHERE t.CodigoEvento = e.CodigoEvento
);
COMMIT TRANSACTION;
