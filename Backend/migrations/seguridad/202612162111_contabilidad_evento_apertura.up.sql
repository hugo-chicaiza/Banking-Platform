/* E4-08 (#386) · Evento de bitácora del inicio sin asiento de apertura. Idempotente. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57920, 'Confirme SeguridadDB antes de registrar el evento de apertura.', 1;

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT v.CodigoEvento, v.Modulo, v.Severidad, v.EnTransaccion
FROM (VALUES
    ('CON_APERTURA', 'contabilidad', 'Sensible', 1)
) AS v (CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento AS t WITH (UPDLOCK, HOLDLOCK)
    WHERE t.CodigoEvento = v.CodigoEvento
);
