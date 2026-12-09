/* E9-14. Cat?logo de auditor?a del corte mensual de cartera. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57997,'Confirme SeguridadDB para el cierre de cartera.',1;
BEGIN TRANSACTION;
IF NOT EXISTS(SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK)
              WHERE CodigoEvento='CRE_CALIFICACION_MENSUAL')
    INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
    VALUES('CRE_CALIFICACION_MENSUAL','creditos','Sensible',1);
COMMIT TRANSACTION;
