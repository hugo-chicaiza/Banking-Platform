/* E9-15 #71. Evento transaccional de aplicación de revisión. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57999,'Confirme la base destino de auditoría de E9-15.',1;
BEGIN TRANSACTION;
IF NOT EXISTS(
    SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK)
    WHERE CodigoEvento='CRE_REFINANCIACION_APLICADA'
)
    INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
    VALUES('CRE_REFINANCIACION_APLICADA','creditos','Sensible',1);
COMMIT TRANSACTION;
