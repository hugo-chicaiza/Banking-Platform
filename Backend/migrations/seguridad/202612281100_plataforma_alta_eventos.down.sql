/* Reversion de eventos de auditoria para el alta de entidad y primer administrador. Repetible. */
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

-- Un tipo ya usado en la bitacora no se borra: se desactiva
DELETE t FROM Auditoria.TipoEvento AS t
WHERE t.CodigoEvento IN ('PLATAFORMA_ENTIDAD_SEMBRADA', 'PLATAFORMA_PRIMER_ADMIN_CREADO')
  AND NOT EXISTS (SELECT 1 FROM Auditoria.vw_Bitacora AS a
                  WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = t.CodigoEvento);
UPDATE Auditoria.TipoEvento SET Estado = 'I'
WHERE CodigoEvento IN ('PLATAFORMA_ENTIDAD_SEMBRADA', 'PLATAFORMA_PRIMER_ADMIN_CREADO');

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
