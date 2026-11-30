/* Revierte 202611292000 solo si los eventos no se usaron. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57614, 'Confirme la base de seguridad (eventos de trazabilidad).', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Auditoria.Auditoria
           WHERE CodigoEvento IN ('CLI_CONSULTADO', 'CLI_REGISTRADO', 'USR_CONSULTADO', 'SEG_CONSULTADO'))
    THROW 57614, 'Los eventos ya tienen registros en la bitácora: no se borran.', 1;
DELETE FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('CLI_CONSULTADO', 'CLI_REGISTRADO', 'USR_CONSULTADO', 'SEG_CONSULTADO');
COMMIT TRANSACTION;
