SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57540, 'Falta confirmar la base Seguridad para E9-04.', 1;

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.Codigo, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES
    ('CRE_SOLICITUD_REGISTRADA', 'creditos', 'Sensible', 1),
    ('CRE_SOLICITUD_EVALUADA', 'creditos', 'Sensible', 1),
    ('CRE_SOLICITUD_DESISTIDA', 'creditos', 'Sensible', 1)
) AS e(Codigo, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento t WHERE t.CodigoEvento=e.Codigo
);
