SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57653, 'Confirme SeguridadDB antes de registrar la consulta de cuentas.', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK) WHERE CodigoEvento = 'CTA_CONSULTA')
    INSERT Auditoria.TipoEvento (CodigoEvento,Modulo,Severidad,EnTransaccion)
    VALUES ('CTA_CONSULTA', 'cuentas', 'Sensible', 0);
IF NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento
               WHERE CodigoEvento = 'CTA_CONSULTA' AND Modulo = 'cuentas'
                 AND Severidad = 'Sensible' AND EnTransaccion = 0 AND Estado = 'A')
    THROW 57653, 'El evento CTA_CONSULTA tiene una definicion incompatible.', 1;
COMMIT TRANSACTION;
