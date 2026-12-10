/* Reversión de 202612101001_caj_limite_efectivo_evento. Solo fuera de producción.
   Retira el tipo de evento únicamente si ningún registro de auditoría lo usa. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57743, N'Confirme SeguridadDB para el evento del máximo de efectivo por caja.', 1;

BEGIN TRANSACTION;
DELETE FROM Auditoria.TipoEvento
WHERE CodigoEvento = 'CAJ_LIMITE_EFECTIVO_ACTUALIZADO'
  AND NOT EXISTS (SELECT 1 FROM Auditoria.Auditoria AS a
                  WHERE a.CodigoEvento = 'CAJ_LIMITE_EFECTIVO_ACTUALIZADO');
COMMIT TRANSACTION;
