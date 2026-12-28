/* Devuelve al catalogo lo cambiado por la entidad 1 y quita Sistema.TareaEntidad. Se niega si
   otra entidad tiene configuracion propia. Antes, retirar la politica de aislamiento de Sistema. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET LOCK_TIMEOUT 10000;
GO
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino (scripts/sql/multientidad/confirmar_base.sql).', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Sistema.TareaEntidad', N'U') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM Sistema.TareaEntidad WHERE IdEntidad <> 1)
        THROW 57952, N'Sistema.TareaEntidad tiene configuracion de otras entidades.', 1;
    UPDATE t SET Estado = COALESCE(p.Estado, t.Estado),
        Programacion = COALESCE(p.Programacion, t.Programacion),
        HorarioHora = COALESCE(p.HorarioHora, t.HorarioHora),
        HorarioIntervaloSeg = COALESCE(p.HorarioIntervaloSeg, t.HorarioIntervaloSeg)
    FROM Sistema.Tarea AS t
    JOIN Sistema.TareaEntidad AS p ON p.Codigo = t.Codigo;
    DROP TABLE Sistema.TareaEntidad;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
