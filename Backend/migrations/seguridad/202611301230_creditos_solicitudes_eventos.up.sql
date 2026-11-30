SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57540, 'Falta confirmar la base Seguridad para E9-04.', 1;

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.Codigo, 'creditos', 'Sensible', 1
FROM (VALUES ('CRE_SOLICITUD_REGISTRADA'), ('CRE_SOLICITUD_EVALUADA'),
             ('CRE_SOLICITUD_DESISTIDA')) AS e(Codigo)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento t WHERE t.CodigoEvento=e.Codigo
);
