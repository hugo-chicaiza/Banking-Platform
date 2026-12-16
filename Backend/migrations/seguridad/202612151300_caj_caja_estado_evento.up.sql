/* Evento de auditoria CAJ_CAJA_ESTADO: activar/desactivar una caja fisica (SeguridadDB). Aditiva. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57941,'Falta confirmar la base destino de CAJ_CAJA_ESTADO.',1;
IF DB_NAME()<>N'SeguridadDB' THROW 57941,'La migracion requiere SeguridadDB.',1;
BEGIN TRANSACTION;
IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoEvento = 'CAJ_CAJA_ESTADO'
)
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('CAJ_CAJA_ESTADO', 'caja', 'Sensible', 1);
COMMIT TRANSACTION;
