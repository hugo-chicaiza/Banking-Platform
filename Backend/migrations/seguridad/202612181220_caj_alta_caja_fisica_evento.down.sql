/* Reversa de CAJ_CAJA_CREADA (SeguridadDB). Un tipo ya usado en la bitacora no se borra: se desactiva. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57941,'Falta confirmar la base destino de CAJ_CAJA_CREADA.',1;
IF DB_NAME()<>N'SeguridadDB' THROW 57941,'La migracion requiere SeguridadDB.',1;
BEGIN TRANSACTION;
 DELETE t FROM Auditoria.TipoEvento t
 WHERE t.CodigoEvento = 'CAJ_CAJA_CREADA'
   AND NOT EXISTS (
       SELECT 1 FROM Auditoria.vw_Bitacora a
       WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = t.CodigoEvento
   );
 UPDATE Auditoria.TipoEvento SET Estado = 'I' WHERE CodigoEvento = 'CAJ_CAJA_CREADA';
COMMIT TRANSACTION;
