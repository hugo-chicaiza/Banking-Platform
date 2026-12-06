/* Usuario `sys`: autor de los eventos de auditoría de las tareas y procesos automáticos.
   Aditiva e idempotente. No puede iniciar sesión: Estado Inactivo y KeyUsuario 'sys'
   (los ids de WorkOS empiezan por user_). Sin AgenciaID: sus eventos van a la Matriz. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57951,'Falta confirmar la base destino del usuario sys.',1;
IF DB_NAME()<>N'SeguridadDB' THROW 57951,'La migracion requiere SeguridadDB.',1;
BEGIN TRANSACTION;

 IF NOT EXISTS (SELECT 1 FROM Organizacion.Usuarios WITH (UPDLOCK, HOLDLOCK) WHERE KeyUsuario = 'sys')
  INSERT Organizacion.Usuarios (NombreUsuario, Nombres, Apellidos, Email, Estado, Cedula, KeyUsuario)
  VALUES ('sys', 'Sistema', 'Automatico', 'sys@sistema.invalid', 'Inactivo', '0000000000', 'sys');

COMMIT TRANSACTION;
