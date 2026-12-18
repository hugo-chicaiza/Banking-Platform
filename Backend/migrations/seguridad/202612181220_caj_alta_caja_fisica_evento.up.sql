/* Evento de auditoria CAJ_CAJA_CREADA: alta de una caja fisica (SeguridadDB). Aditiva. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57941,'Falta confirmar la base destino de CAJ_CAJA_CREADA.',1;
IF DB_NAME()<>N'SeguridadDB' THROW 57941,'La migracion requiere SeguridadDB.',1;
BEGIN TRANSACTION;
IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoEvento = 'CAJ_CAJA_CREADA'
)
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('CAJ_CAJA_CREADA', 'caja', 'Sensible', 1);
IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento
    WHERE CodigoEvento = 'CAJ_CAJA_CREADA' AND Modulo = 'caja'
      AND Severidad = 'Sensible' AND EnTransaccion = 1 AND Estado = 'A'
)
    THROW 57941,'CAJ_CAJA_CREADA existe con otra definicion.',1;
COMMIT TRANSACTION;
