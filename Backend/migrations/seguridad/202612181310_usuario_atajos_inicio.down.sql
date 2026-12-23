/* Reversa: elimina la tabla de atajos personalizados de inicio. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57943,'Falta confirmar la base destino de atajos de inicio.',1;
IF DB_NAME()<>N'SeguridadDB'
 THROW 57943,'La migracion requiere SeguridadDB.',1;
BEGIN TRANSACTION;
DROP TABLE IF EXISTS Organizacion.UsuarioAtajoInicio;
COMMIT TRANSACTION;
