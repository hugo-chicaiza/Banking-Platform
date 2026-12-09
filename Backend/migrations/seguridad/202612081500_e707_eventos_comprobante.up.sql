/* E7-07 · Eventos de impresión del comprobante (SeguridadDB). Repetible. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57961, 'Confirme la base destino de E7-07.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57961, 'Falta Auditoria.TipoEvento (202611191000).', 1;

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT v.CodigoEvento, v.Modulo, v.Severidad, v.EnTransaccion
FROM (VALUES
    ('TRX_COMPROBANTE_IMPRESO', 'transacciones', 'Informativo', 1),
    ('TRX_COMPROBANTE_REIMPRESO', 'transacciones', 'Sensible', 1)
) AS v (CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento AS e WITH (UPDLOCK, HOLDLOCK)
    WHERE e.CodigoEvento = v.CodigoEvento
);
