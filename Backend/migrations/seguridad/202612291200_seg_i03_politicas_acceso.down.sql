-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58070, N'Confirme SeguridadDB como destino de la reversión de SEG-I03.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Seguridad.PermisoIncompatible', N'U') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM sys.security_predicates
               WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Seguridad')
                 AND target_object_id = OBJECT_ID(N'Seguridad.PermisoIncompatible'))
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
            DROP FILTER PREDICATE ON Seguridad.PermisoIncompatible,
            DROP BLOCK PREDICATE ON Seguridad.PermisoIncompatible,
            DROP FILTER PREDICATE ON Seguridad.HorarioRolPermiso,
            DROP BLOCK PREDICATE ON Seguridad.HorarioRolPermiso,
            DROP FILTER PREDICATE ON Seguridad.PermisoCampoRol,
            DROP BLOCK PREDICATE ON Seguridad.PermisoCampoRol,
            DROP FILTER PREDICATE ON Seguridad.RolCritico,
            DROP BLOCK PREDICATE ON Seguridad.RolCritico;');
    IF EXISTS (SELECT 1 FROM Seguridad.HorarioRolPermiso WITH (TABLOCKX, HOLDLOCK))
       OR EXISTS (SELECT 1 FROM Seguridad.PermisoCampoRol WITH (TABLOCKX, HOLDLOCK))
       OR EXISTS (SELECT 1 FROM Seguridad.RolCritico WITH (TABLOCKX, HOLDLOCK))
       OR EXISTS (
           SELECT 1 FROM Seguridad.PermisoIncompatible WITH (TABLOCKX, HOLDLOCK)
           WHERE PermisoA <> 'tarjetas.aprobarSolicitud' OR PermisoB <> 'tarjetas.emitir'
              OR Motivo <> N'La emisión y la aprobación de la tarjeta se separan.'
       )
        THROW 58072, N'La reversión eliminaría políticas de acceso configuradas.', 1;
    DROP TABLE Seguridad.RolCritico, Seguridad.PermisoCampoRol,
        Seguridad.HorarioRolPermiso, Seguridad.PermisoIncompatible;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
