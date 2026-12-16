SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57613, 'Confirme SeguridadDB antes de aplicar E1-03.', 1;

DECLARE @permiso nvarchar(128) =
    LTRIM(RTRIM(CONVERT(nvarchar(128), SESSION_CONTEXT(N'e104_permiso_aprobar_roles'))));
IF ISNULL(@permiso, N'') = N''
    THROW 57613, 'Falta el permiso institucional de aprobacion de roles.', 1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoTransaccion = 'SEG-USUARIO-ALTA'
      AND (BaseObjetivo <> 'seguridad' OR RolesEjecucion <> N'["ADMIN"]'
           OR PermisoAprobacion <> @permiso OR EsSensible <> 1 OR Estado <> 'A')
)
    THROW 57613, 'La configuracion existente de E1-03 es incompatible.', 1;

IF NOT EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoTransaccion = 'SEG-USUARIO-ALTA'
)
    INSERT INTO Seguridad.TransaccionesInterfaz
        (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion,
         PermisoAprobacion, EsSensible, Estado)
    VALUES ('SEG-USUARIO-ALTA', N'Alta privilegiada de usuario', 'Seguridad', 'seguridad',
            N'["ADMIN"]', @permiso, 1, 'A');
COMMIT TRANSACTION;
