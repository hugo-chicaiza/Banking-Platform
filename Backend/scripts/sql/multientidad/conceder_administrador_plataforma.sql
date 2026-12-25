/* Concesion de administrador de plataforma (paso de datos, aparte de las migraciones).
   Requiere 202612251000_plataforma_entidades aplicada. Repetible y queda en la bitacora con
   el login que la ejecuta. El UsuarioID es el de Organizacion.Usuarios de SeguridadDB; lo
   escribe el operador, que debe verificar el correo que se muestra. El usuario ya tiene que
   haber ingresado una vez y no tener cambios de cuenta pendientes.

     sqlcmd -S <servidor> -d <SeguridadDB> -U <login> -b -I -v BaseDestino=<SeguridadDB> UsuarioID=<id> -i scripts/sql/multientidad/conceder_administrador_plataforma.sql

   Para retirarla: retirar_administrador_plataforma.sql */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF DB_NAME() <> N'$(BaseDestino)'
    THROW 57960, N'La base conectada no es la base destino indicada.', 1;
EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = 1;

BEGIN TRANSACTION;

IF NOT EXISTS (SELECT 1 FROM Organizacion.Usuarios
               WHERE UsuarioID = $(UsuarioID) AND Estado = 'Activo' AND KeyUsuario IS NOT NULL)
    THROW 57961, N'No existe un usuario activo y vinculado con ese UsuarioID.', 1;
IF EXISTS (SELECT 1 FROM Seguridad.SincronizacionProveedor
           WHERE UsuarioID = $(UsuarioID) AND Estado = 'Pendiente')
    THROW 57962, N'El usuario tiene una sincronizacion pendiente; resuelvala antes.', 1;

SELECT UsuarioID, NombreUsuario, Email FROM Organizacion.Usuarios WHERE UsuarioID = $(UsuarioID);

IF NOT EXISTS (SELECT 1 FROM Seguridad.AdministradorPlataforma WHERE UsuarioID = $(UsuarioID))
BEGIN
    INSERT INTO Seguridad.AdministradorPlataforma (UsuarioID) VALUES ($(UsuarioID));
    DECLARE @detalle varchar(500) = CONCAT('Concesion por script, login=', ORIGINAL_LOGIN());
    EXEC Auditoria.usp_RegistrarEvento
        @UsuarioID = NULL, @NombreAccion = 'PLATAFORMA_ADMIN_CONCEDIDO',
        @TablaAfectada = 'Seguridad.AdministradorPlataforma', @IDRegistro = '$(UsuarioID)',
        @DireccionIP = NULL, @Descripcion = @detalle,
        @Resultado = 'Exitoso', @RolesWorkOS = NULL,
        @CodigoEvento = 'PLATAFORMA_ADMIN_CONCEDIDO', @Canal = 'SCRIPT';
END;

COMMIT TRANSACTION;
