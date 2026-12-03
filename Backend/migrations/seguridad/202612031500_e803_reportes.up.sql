/* E8-03 #414 · Eventos de auditoría del motor de reportes (SeguridadDB). Aditiva. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57801,'Falta confirmar la base destino de E8-03.',1;
IF DB_NAME()<>N'SeguridadDB' THROW 57801,'La migracion requiere SeguridadDB.',1;
BEGIN TRANSACTION;
 INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
 SELECT e.CodigoEvento, 'reportes', 'Sensible', 0
 FROM (VALUES ('REP_EJECUCION'), ('REP_EXPORTACION')) AS e(CodigoEvento)
 WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK) WHERE CodigoEvento = e.CodigoEvento);
COMMIT TRANSACTION;
