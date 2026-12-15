/* Reversa de E8-08b (SeguridadDB). Un tipo de evento ya usado en Auditoria no se borra: se desactiva. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57940,'Falta confirmar la base destino de E8-08b.',1;
IF DB_NAME()<>N'SeguridadDB' THROW 57940,'La migracion requiere SeguridadDB.',1;
BEGIN TRANSACTION;
 DELETE t FROM Auditoria.TipoEvento t
 WHERE t.CodigoEvento = 'SIS_TAREA_ESTADO'
   AND NOT EXISTS (
       SELECT 1 FROM Auditoria.vw_Bitacora a
       WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = t.CodigoEvento
   );
 UPDATE Auditoria.TipoEvento SET Estado = 'I' WHERE CodigoEvento = 'SIS_TAREA_ESTADO';
COMMIT TRANSACTION;
