SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57663,'Confirme SeguridadDB para E9-06.',1;
BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT v.Codigo,v.Modulo,v.Severidad,1
FROM (VALUES ('CRE_DECISION', 'creditos', 'Sensible'),
             ('CRE_PLAN_GUARDADO', 'creditos', 'Sensible'),
             ('CRE_PLAN_DESCARGADO', 'creditos', 'Sensible')) v(Codigo,Modulo,Severidad)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK,HOLDLOCK)
                  WHERE CodigoEvento=v.Codigo);
IF (SELECT COUNT(*) FROM Auditoria.TipoEvento
    WHERE CodigoEvento IN ('CRE_DECISION','CRE_PLAN_GUARDADO','CRE_PLAN_DESCARGADO')
      AND Modulo='creditos' AND Severidad='Sensible' AND EnTransaccion=1 AND Estado='A')<>3
    THROW 57663,'Eventos E9-06 incompatibles.',1;
COMMIT TRANSACTION;
SELECT CodigoEvento,Estado,EnTransaccion FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('CRE_DECISION','CRE_PLAN_GUARDADO','CRE_PLAN_DESCARGADO');
