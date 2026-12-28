SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 56115, N'Confirme la base cooperativa para revertir la protección del vínculo.', 1;

BEGIN TRANSACTION;
DROP TRIGGER IF EXISTS Contabilidad.trg_AsientoContable_VinculoDiaCerrado;
COMMIT TRANSACTION;
