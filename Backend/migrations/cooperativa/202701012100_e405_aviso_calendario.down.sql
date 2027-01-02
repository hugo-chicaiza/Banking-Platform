-- multientidad: por-entidad
/* Retira la regla del aviso del calendario solo si nadie la configuro ni hay alertas suyas. */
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
    THROW 58461, N'Confirme CooperativaDB como destino.', 1;
DECLARE @entidad smallint = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'));
IF @entidad IS NULL
    THROW 58461, N'Falta la entidad de la migracion.', 1;
IF OBJECT_ID(N'Notificaciones.ReglaNegocio', N'U') IS NULL
    THROW 58461, N'Aplique antes 202612292100_not_i04_alertas_negocio.', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF EXISTS (SELECT 1 FROM Notificaciones.ReglaNegocio WITH (UPDLOCK, HOLDLOCK)
           WHERE IdEntidad = @entidad AND Codigo = 'CALENDARIO_POR_VENCER' AND Version > 1)
   OR EXISTS (SELECT 1 FROM Notificaciones.AlertaNegocio WITH (UPDLOCK, HOLDLOCK)
              WHERE IdEntidad = @entidad AND CodigoRegla = 'CALENDARIO_POR_VENCER')
    THROW 58462, N'La regla del calendario ya se uso; no se puede quitar.', 1;
DELETE Notificaciones.ReglaNegocio
WHERE IdEntidad = @entidad AND Codigo = 'CALENDARIO_POR_VENCER';

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
