/* E4-06 (#384), PR 2 · Eventos de auditoría del cierre diario.
   - CON_CIERRE_DIARIO: el día quedó CERRADO. Se encola en la misma transacción que
     registra el cierre (EnTransaccion = 1).
   - CON_CIERRE_BLOQUEADO: alguna verificación falló. Se registra después, porque la
     transacción no escribió nada (EnTransaccion = 0).
   Sin tablas variables: los códigos van como literales y toman la intercalación de la
   columna. Idempotente. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57860, 'Confirme SeguridadDB antes de registrar los eventos del cierre diario.', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoEvento = 'CON_CIERRE_DIARIO'
)
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('CON_CIERRE_DIARIO', 'contabilidad', 'Sensible', 1);

IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoEvento = 'CON_CIERRE_BLOQUEADO'
)
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('CON_CIERRE_BLOQUEADO', 'contabilidad', 'Sensible', 0);

IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento
    WHERE CodigoEvento = 'CON_CIERRE_DIARIO' AND Modulo = 'contabilidad'
      AND Severidad = 'Sensible' AND EnTransaccion = 1 AND Estado = 'A'
)
OR NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento
    WHERE CodigoEvento = 'CON_CIERRE_BLOQUEADO' AND Modulo = 'contabilidad'
      AND Severidad = 'Sensible' AND EnTransaccion = 0 AND Estado = 'A'
)
    THROW 57860, 'Un evento del cierre diario existe con otra definicion.', 1;
COMMIT TRANSACTION;
