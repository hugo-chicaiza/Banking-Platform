-- multientidad: una-vez
/* GOB-I02 · Evento de auditoría de la entrega de un certificado de aportación. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme la base destino de GOB-I02.', 1;
BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT 'CTA_CERTIFICADO_COPIA', 'cuentas', 'Sensible', 1
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
                  WHERE CodigoEvento = 'CTA_CERTIFICADO_COPIA');
IF NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento
               WHERE CodigoEvento = 'CTA_CERTIFICADO_COPIA' AND Modulo = 'cuentas'
                 AND Severidad = 'Sensible' AND EnTransaccion = 1 AND Estado = 'A')
    THROW 57995, N'El evento existente no coincide con el contrato de auditoría.', 1;
COMMIT TRANSACTION;
