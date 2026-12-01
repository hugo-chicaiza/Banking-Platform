SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57550, 'Falta confirmar la base Seguridad para E9-05.', 1;

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.Codigo, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES
    ('CRE_GARANTE_REGISTRADO', 'creditos', 'Sensible', 1),
    ('CRE_GARANTE_BIEN_REGISTRADO', 'creditos', 'Sensible', 1),
    ('CRE_GARANTE_VINCULADO', 'creditos', 'Sensible', 1)
) e(Codigo,Modulo,Severidad,EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento t WHERE t.CodigoEvento=e.Codigo);
