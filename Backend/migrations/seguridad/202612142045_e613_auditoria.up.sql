SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57813, 'Confirme SeguridadDB para los eventos E6-13.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57813, 'Falta el catalogo de eventos de auditoria.', 1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoEvento IN ('CTA_INTERES_DEVENGADO', 'CTA_INTERES_PAGADO')
      AND (Modulo <> 'cuentas' OR Severidad <> 'Sensible' OR EnTransaccion <> 1 OR Estado <> 'A')
)
    THROW 57813, 'Existe un tipo de evento E6-13 incompatible.', 1;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT codigos.CodigoEvento, 'cuentas', 'Sensible', 1
FROM (VALUES ('CTA_INTERES_DEVENGADO'), ('CTA_INTERES_PAGADO')) codigos(CodigoEvento)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoEvento = codigos.CodigoEvento
);
COMMIT TRANSACTION;

