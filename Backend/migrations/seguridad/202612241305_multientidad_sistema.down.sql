/* Reversion de multientidad, fase 1: SeguridadDB, esquema Sistema. Se niega si alguna fila es de
   una entidad distinta de 1. */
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
IF COL_LENGTH(N'[Sistema].[ResumenAprobaciones]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Sistema].[ResumenAprobaciones] WHERE IdEntidad <> 1) THROW 57952, N''Sistema.ResumenAprobaciones tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Sistema].[ResumenAprobaciones] DROP CONSTRAINT IF EXISTS [DF_ResumenAprobaciones_IdEntidad];
    ALTER TABLE [Sistema].[ResumenAprobaciones] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Sistema].[TareaEjecucion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Sistema].[TareaEjecucion] WHERE IdEntidad <> 1) THROW 57952, N''Sistema.TareaEjecucion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Sistema].[TareaEjecucion] DROP CONSTRAINT IF EXISTS [DF_TareaEjecucion_IdEntidad];
    ALTER TABLE [Sistema].[TareaEjecucion] DROP COLUMN IdEntidad;
END;

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'ResumenAprobaciones', N'Propia'),
    (N'Tarea', N'Com' + NCHAR(250) + N'n'),
    (N'TareaEjecucion', N'Propia');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.sp_dropextendedproperty @name=N''multientidad'',' + N' @level0type=N''SCHEMA'', @level0name=N''Sistema'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Sistema].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Sistema].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
