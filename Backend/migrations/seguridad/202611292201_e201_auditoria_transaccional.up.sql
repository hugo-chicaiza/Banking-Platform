SET XACT_ABORT ON;
IF ISNULL(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57629, 'Confirme la base de Seguridad.', 1;

BEGIN TRANSACTION;
UPDATE Auditoria.TipoEvento
SET EnTransaccion = 1
WHERE CodigoEvento IN ('CON_CORTE_PREPARADO', 'CON_CORTE_APROBADO')
  AND Modulo = 'contabilidad' AND Severidad = 'Sensible' AND Estado = 'A';
IF @@ROWCOUNT <> 2
    THROW 57629, 'Faltan los eventos de corte del catalogo de trazabilidad.', 1;

IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK,HOLDLOCK)
    WHERE CodigoEvento = 'CON_CORTE_EJECUTADO'
)
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('CON_CORTE_EJECUTADO','contabilidad','Sensible',1);
IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WHERE CodigoEvento = 'CON_CORTE_EJECUTADO'
      AND Modulo = 'contabilidad' AND Severidad = 'Sensible' AND Estado = 'A' AND EnTransaccion = 1
)
    THROW 57629, 'El evento de ejecucion tiene una definicion incompatible.', 1;
COMMIT TRANSACTION;
