/* E8-07 · Evento de auditoría para consulta de historial e indicadores de aprobaciones (SeguridadDB). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57920,'Falta confirmar la base destino de E8-07.',1;
IF DB_NAME()<>N'SeguridadDB' THROW 57920,'La migracion requiere SeguridadDB.',1;
BEGIN TRANSACTION;
 INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
 SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
 FROM (VALUES ('APR_HISTORIAL_CONSULTA', 'aprobaciones', 'Informativo', 0))
  AS e(CodigoEvento, Modulo, Severidad, EnTransaccion)
 WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK) WHERE CodigoEvento = e.CodigoEvento);
COMMIT TRANSACTION;
