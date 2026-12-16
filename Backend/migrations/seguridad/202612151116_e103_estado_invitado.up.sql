SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57613, 'Confirme SeguridadDB antes de aplicar E1-03.', 1;

BEGIN TRANSACTION;
DECLARE @restriccion int = OBJECT_ID(N'Organizacion.CHK_Usuarios_Estado', N'C');
IF @restriccion IS NULL
    THROW 57613, 'Falta el CHECK institucional de estado de usuarios.', 1;

IF NOT EXISTS (
    SELECT 1 FROM sys.check_constraints
    WHERE object_id=@restriccion AND definition LIKE N'%''Invitado''%'
      AND is_disabled=0 AND is_not_trusted=0
)
BEGIN
    ALTER TABLE Organizacion.Usuarios DROP CONSTRAINT CHK_Usuarios_Estado;
    ALTER TABLE Organizacion.Usuarios WITH CHECK ADD CONSTRAINT CHK_Usuarios_Estado
        CHECK (Estado IN ('Activo','Inactivo','Bloqueado','Invitado'));
END;
COMMIT TRANSACTION;
