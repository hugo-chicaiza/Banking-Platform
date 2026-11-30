SET XACT_ABORT ON;
IF ISNULL(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57629, 'Confirme la base de Seguridad.', 1;

BEGIN TRANSACTION;
UPDATE Auditoria.TipoEvento
SET EnTransaccion = 0
WHERE CodigoEvento IN ('CON_CORTE_PREPARADO', 'CON_CORTE_APROBADO')
  AND Modulo = 'contabilidad' AND Severidad = 'Sensible' AND Estado = 'A';

/* Ejecutar tras detener los productores y vaciar la bandeja E201. */
IF NOT EXISTS (SELECT 1 FROM Auditoria.vw_Bitacora WHERE CodigoEvento = 'CON_CORTE_EJECUTADO')
    DELETE Auditoria.TipoEvento
    WHERE CodigoEvento = 'CON_CORTE_EJECUTADO'
      AND Modulo = 'contabilidad' AND Severidad = 'Sensible' AND Estado = 'A' AND EnTransaccion = 1;
COMMIT TRANSACTION;
