/* Reversa del usuario `sys`. Si ya firmó eventos de auditoría no se borra (la bitácora
   solo admite inserciones y su FK lo impediría): queda Inactivo. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57951,'Falta confirmar la base destino del usuario sys.',1;
IF DB_NAME()<>N'SeguridadDB' THROW 57951,'La migracion requiere SeguridadDB.',1;
BEGIN TRANSACTION;

 DELETE u FROM Organizacion.Usuarios AS u
 WHERE u.KeyUsuario = 'sys'
   AND NOT EXISTS (SELECT 1 FROM Auditoria.Auditoria AS a WHERE a.UsuarioID = u.UsuarioID);

COMMIT TRANSACTION;
