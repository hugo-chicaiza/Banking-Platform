/* Concesion de administrador de plataforma (paso de datos, aparte de las migraciones).
   Requiere 202612251000_plataforma_entidades aplicada. Repetible y queda en la bitacora.
   El UsuarioID es el de Organizacion.Usuarios de SeguridadDB; lo escribe el operador.

     sqlcmd -S <servidor> -d <SeguridadDB> -U <login> -b -I -v UsuarioID=<id> -i scripts/sql/multientidad/conceder_administrador_plataforma.sql

   Para retirarla: DELETE FROM Seguridad.AdministradorPlataforma WHERE UsuarioID = <id>; */
SET NOCOUNT ON;
SET XACT_ABORT ON;
EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = 1;

BEGIN TRANSACTION;

IF NOT EXISTS (SELECT 1 FROM Organizacion.Usuarios
               WHERE UsuarioID = $(UsuarioID) AND Estado = 'Activo')
    THROW 57960, N'No existe un usuario activo con ese UsuarioID.', 1;

IF NOT EXISTS (SELECT 1 FROM Seguridad.AdministradorPlataforma WHERE UsuarioID = $(UsuarioID))
BEGIN
    INSERT INTO Seguridad.AdministradorPlataforma (UsuarioID) VALUES ($(UsuarioID));
    EXEC Auditoria.usp_RegistrarEvento
        @UsuarioID = NULL, @NombreAccion = 'PLATAFORMA_ADMIN_CONCEDIDO',
        @TablaAfectada = 'Seguridad.AdministradorPlataforma', @IDRegistro = '$(UsuarioID)',
        @DireccionIP = NULL, @Descripcion = 'Concesion de administrador de plataforma por script',
        @Resultado = 'Exitoso', @RolesWorkOS = NULL, @Canal = 'SCRIPT';
END;

COMMIT TRANSACTION;
