SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')), N'')<>DB_NAME()
    THROW 57667,'Confirme SeguridadDB para revertir E9-07.',1;
BEGIN TRANSACTION;
IF EXISTS(SELECT 1 FROM Auditoria.EventoDetalle WHERE CodigoEvento='CRE_DOCUMENTO_FIRMADO')
 OR EXISTS(SELECT 1 FROM Auditoria.EventoDetalleArchivo WHERE CodigoEvento='CRE_DOCUMENTO_FIRMADO')
    THROW 57667,'Existe historial de firmas; preserve el catalogo.',1;
DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento='CRE_DOCUMENTO_FIRMADO';
COMMIT TRANSACTION;
