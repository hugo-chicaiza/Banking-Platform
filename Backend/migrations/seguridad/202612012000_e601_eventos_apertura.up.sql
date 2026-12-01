SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57654, 'Confirme SeguridadDB antes de cambiar el catalogo E6-01.', 1;

BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT v.Codigo, 'cuentas', 'Sensible', 1
FROM (VALUES ('CTA_APERTURA'), ('CTA_ANULACION')) AS v(Codigo)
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
