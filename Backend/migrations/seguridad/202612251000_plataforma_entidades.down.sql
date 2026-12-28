/* Reversion de la administracion de entidades. Se niega si hay entidades registradas ademas
   de la 1. Retira las concesiones de administrador de plataforma. */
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
GO

IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino (scripts/sql/multientidad/confirmar_base.sql).', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF EXISTS (SELECT 1 FROM Organizacion.Entidad WHERE IdEntidad <> 1)
    THROW 57952, N'Hay entidades registradas; respaldelas antes de revertir.', 1;

-- Un tipo ya usado en la bitacora no se borra: se desactiva
DELETE t FROM Auditoria.TipoEvento AS t
WHERE t.CodigoEvento LIKE 'PLATAFORMA[_]%'
  AND NOT EXISTS (SELECT 1 FROM Auditoria.vw_Bitacora AS a
                  WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = t.CodigoEvento);
UPDATE Auditoria.TipoEvento SET Estado = 'I' WHERE CodigoEvento LIKE 'PLATAFORMA[_]%';

DROP TABLE IF EXISTS Seguridad.AdministradorPlataforma;
DROP INDEX IF EXISTS UX_Entidad_RUC ON Organizacion.Entidad;
ALTER TABLE Organizacion.Entidad DROP CONSTRAINT IF EXISTS DF_Entidad_Referencia;
ALTER TABLE Organizacion.Entidad DROP COLUMN IF EXISTS Nombre, RUC, Referencia;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
