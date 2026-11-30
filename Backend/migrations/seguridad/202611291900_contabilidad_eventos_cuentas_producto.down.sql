/* Revierte 202611291900 solo si los eventos no se usaron. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57613, 'Confirme la base de seguridad (eventos de cuentas por producto).', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Auditoria.Auditoria WHERE CodigoEvento IN ('CON_MAPEO_CONSULTADO', 'CON_MAPEO_SOLICITADO'))
    THROW 57613, 'Los eventos ya tienen registros en la bitácora: no se borran.', 1;
DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento IN ('CON_MAPEO_CONSULTADO', 'CON_MAPEO_SOLICITADO');
COMMIT TRANSACTION;
