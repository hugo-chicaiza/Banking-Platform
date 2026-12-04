/* Reversa de E8-07 (SeguridadDB). Si ya tiene registros en Auditoria.Auditoria no se elimina. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57920,'Falta confirmar la base destino de E8-07.',1;
IF DB_NAME()<>N'SeguridadDB' THROW 57920,'La migracion requiere SeguridadDB.',1;
BEGIN TRANSACTION;
 DELETE FROM Auditoria.TipoEvento
 WHERE CodigoEvento = 'APR_HISTORIAL_CONSULTA'
   AND NOT EXISTS (SELECT 1 FROM Auditoria.Auditoria a WHERE a.CodigoEvento = 'APR_HISTORIAL_CONSULTA');
COMMIT TRANSACTION;
