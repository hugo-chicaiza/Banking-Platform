/* Cuentas por producto (2026-11-29): auditoría al consultar y al solicitar cambios.
   La ejecución aprobada ya tiene CON_MAPEO_PROGRAMADO. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57613, 'Confirme la base de seguridad (eventos de cuentas por producto).', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK) WHERE CodigoEvento = 'CON_MAPEO_CONSULTADO')
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('CON_MAPEO_CONSULTADO', 'contabilidad', 'Informativo', 0);
IF NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK) WHERE CodigoEvento = 'CON_MAPEO_SOLICITADO')
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('CON_MAPEO_SOLICITADO', 'contabilidad', 'Sensible', 0);
IF NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WHERE CodigoEvento = 'CON_MAPEO_CONSULTADO'
               AND Modulo = 'contabilidad' AND Severidad = 'Informativo' AND EnTransaccion = 0 AND Estado = 'A')
   OR NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WHERE CodigoEvento = 'CON_MAPEO_SOLICITADO'
               AND Modulo = 'contabilidad' AND Severidad = 'Sensible' AND EnTransaccion = 0 AND Estado = 'A')
    THROW 57613, 'Los eventos de cuentas por producto existen con otra definición.', 1;
COMMIT TRANSACTION;
