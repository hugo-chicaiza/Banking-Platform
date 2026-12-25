/* Retira la concesion de administrador de plataforma. Surte efecto en la siguiente peticion
   y queda en la bitacora con el login que la ejecuta. Repetible.

     sqlcmd -S <servidor> -d <SeguridadDB> -U <login> -b -I -v BaseDestino=<SeguridadDB> UsuarioID=<id> -i scripts/sql/multientidad/retirar_administrador_plataforma.sql */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF DB_NAME() <> N'$(BaseDestino)'
    THROW 57960, N'La base conectada no es la base destino indicada.', 1;
EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = 1;

BEGIN TRANSACTION;

DELETE FROM Seguridad.AdministradorPlataforma WHERE UsuarioID = $(UsuarioID);
IF @@ROWCOUNT = 1
BEGIN
    DECLARE @detalle varchar(500) = CONCAT('Retiro por script, login=', ORIGINAL_LOGIN());
    EXEC Auditoria.usp_RegistrarEvento
        @UsuarioID = NULL, @NombreAccion = 'PLATAFORMA_ADMIN_RETIRADO',
        @TablaAfectada = 'Seguridad.AdministradorPlataforma', @IDRegistro = '$(UsuarioID)',
        @DireccionIP = NULL, @Descripcion = @detalle,
        @Resultado = 'Exitoso', @RolesWorkOS = NULL,
        @CodigoEvento = 'PLATAFORMA_ADMIN_RETIRADO', @Canal = 'SCRIPT';
END;

COMMIT TRANSACTION;
