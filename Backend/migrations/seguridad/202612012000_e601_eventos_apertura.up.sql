SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57654, 'Confirme SeguridadDB antes de cambiar el catalogo E6-01.', 1;

BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT v.Codigo, v.Modulo, v.Severidad, v.EnTransaccion
FROM (VALUES
    ('CTA_APERTURA', 'cuentas', 'Sensible', 1),
    ('CTA_ANULACION', 'cuentas', 'Sensible', 1)
) AS v(Codigo, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK,HOLDLOCK) WHERE CodigoEvento=v.Codigo
);
IF EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento
    WHERE CodigoEvento IN ('CTA_APERTURA','CTA_ANULACION')
      AND (Modulo<>'cuentas' OR Severidad<>'Sensible' OR EnTransaccion<>1 OR Estado<>'A')
)
    THROW 57654, 'La definicion existente del evento E6-01 es incompatible.', 1;
COMMIT TRANSACTION;
