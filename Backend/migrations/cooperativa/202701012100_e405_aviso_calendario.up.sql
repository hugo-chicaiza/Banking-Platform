-- multientidad: por-entidad
/* E4-05 (#2357) · Regla que avisa 60 dias antes de que termine el calendario contable.
   Nace inactiva y sin responsable, como las demas. Una entidad nueva la recibe con la siembra.
   Repetible. */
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

INSERT Notificaciones.ReglaNegocio (IdEntidad, Codigo, Umbral, FrecuenciaMinutos)
SELECT @entidad, 'CALENDARIO_POR_VENCER', 60, 60
WHERE NOT EXISTS (SELECT 1 FROM Notificaciones.ReglaNegocio WITH (UPDLOCK, HOLDLOCK)
                  WHERE IdEntidad = @entidad AND Codigo = 'CALENDARIO_POR_VENCER');

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
