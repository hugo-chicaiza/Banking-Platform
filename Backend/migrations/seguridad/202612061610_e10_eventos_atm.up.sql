/* E10 · Eventos de auditoría del canal ATM (SeguridadDB). Repetible. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57208,'Falta confirmar la base destino de la migracion.',1;
IF OBJECT_ID('Auditoria.TipoEvento','U') IS NULL THROW 57208,'Falta Auditoria.TipoEvento (202611191000).',1;
MERGE Auditoria.TipoEvento AS d USING (VALUES
  ('ATM_TERMINAL_EDITADO', 'atm', 'Sensible', 1),
  ('ATM_OPERACION', 'atm', 'Sensible', 1),
  ('ATM_RECHAZADA', 'atm', 'Sensible', 1),
  ('ATM_ABASTECIMIENTO', 'atm', 'Sensible', 1),
  ('ATM_DESCARGA', 'atm', 'Sensible', 1),
  ('ATM_CUADRE', 'atm', 'Sensible', 1)
) AS o(CodigoEvento, Modulo, Severidad, EnTransaccion) ON d.CodigoEvento=o.CodigoEvento
WHEN MATCHED THEN UPDATE SET Modulo=o.Modulo, Severidad=o.Severidad, EnTransaccion=o.EnTransaccion
WHEN NOT MATCHED THEN INSERT(CodigoEvento, Modulo, Severidad, EnTransaccion) VALUES(o.CodigoEvento, o.Modulo, o.Severidad, o.EnTransaccion);
