SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57901, N'Confirme la base destino del evento E7-10.', 1;

INSERT Auditoria.TipoEvento (CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT e.Codigo,e.Modulo,e.Severidad,e.EnTransaccion
FROM (VALUES ('CAJ_APORTE','caja','Sensible',1),
             ('CAJ_PAGO_REDENCION','caja','Sensible',1)) AS e(Codigo,Modulo,Severidad,EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento t WHERE t.CodigoEvento=e.Codigo);
