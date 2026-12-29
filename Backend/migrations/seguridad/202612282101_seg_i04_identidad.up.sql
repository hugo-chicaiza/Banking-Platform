-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57950,'Confirme SeguridadDB.',1;
BEGIN TRANSACTION;
IF COL_LENGTH('Organizacion.Usuarios','CortePersonalUTC') IS NULL
 THROW 57953,'Aplique primero SEG-I04 1002.',1;
IF COL_LENGTH('Organizacion.Usuarios','IdentidadPersonalUTC') IS NULL
 ALTER TABLE Organizacion.Usuarios ADD IdentidadPersonalUTC datetime2 NULL;
IF NOT EXISTS(SELECT 1 FROM Auditoria.TipoEvento WHERE CodigoEvento='SEG_DESBLOQUEO')
 INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
 VALUES('SEG_DESBLOQUEO','seguridad','Seguridad',1);
COMMIT;
