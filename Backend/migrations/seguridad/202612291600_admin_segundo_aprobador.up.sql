-- multientidad: una-vez
/* Administrador lo aprueba un segundo administrador (cola E0-08). Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58070, N'Confirme SeguridadDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;

INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion, PermisoAprobacion, EsSensible, Estado)
SELECT t.Codigo, t.Nombre, 'Seguridad', 'seguridad', N'["ADMIN"]', 'seg:admin:aprobar', 1, 'A'
FROM (VALUES ('SEG-ADMIN-ROL', N'Otorgar el rol Administrador'),
             ('SEG-ADMIN-ALTA', N'Crear un usuario Administrador')) AS t(Codigo, Nombre)
WHERE NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
                  WHERE CodigoTransaccion = t.Codigo);
UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'A'
WHERE CodigoTransaccion IN ('SEG-ADMIN-ROL', 'SEG-ADMIN-ALTA') AND Estado <> 'A';

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
