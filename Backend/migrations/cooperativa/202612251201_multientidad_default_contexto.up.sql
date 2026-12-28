/* Multientidad: el DEFAULT de IdEntidad de toda tabla Propia sale de SESSION_CONTEXT; sin contexto
   sigue valiendo 1. Mismo nombre de restriccion. No cambia filas. Lo exige la fase 3. Repetible. */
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
IF OBJECT_ID(N'Organizacion.Entidad', N'U') IS NULL
    THROW 57950, N'Falta la fase 1.', 1;
DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max),
        N'ALTER TABLE ' + QUOTENAME(s.name) + N'.' + QUOTENAME(t.name) + N' DROP CONSTRAINT ' + QUOTENAME(d.name)
        + N'; ALTER TABLE ' + QUOTENAME(s.name) + N'.' + QUOTENAME(t.name) + N' ADD CONSTRAINT ' + QUOTENAME(d.name)
        + N' DEFAULT (ISNULL(CONVERT(smallint, SESSION_CONTEXT(N''IdEntidad'')), 1)) FOR IdEntidad;'), N'')
    FROM sys.tables AS t
    JOIN sys.schemas AS s ON s.schema_id = t.schema_id
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.major_id = t.object_id AND p.minor_id = 0 AND p.name = N'multientidad'
    JOIN sys.columns AS c ON c.object_id = t.object_id AND c.name = N'IdEntidad'
    JOIN sys.default_constraints AS d ON d.object_id = c.default_object_id
    WHERE CONVERT(nvarchar(40), p.value) = N'Propia' AND d.definition = N'((1))');
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM sys.tables AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.major_id = t.object_id AND p.minor_id = 0 AND p.name = N'multientidad'
    LEFT JOIN sys.columns AS c ON c.object_id = t.object_id AND c.name = N'IdEntidad'
    LEFT JOIN sys.default_constraints AS d ON d.object_id = c.default_object_id
    WHERE CONVERT(nvarchar(40), p.value) = N'Propia'
      AND ISNULL(LOWER(d.definition), N'') NOT LIKE N'%session[_]context%')
    THROW 57952, N'Hay tablas propias sin el DEFAULT de IdEntidad desde el contexto.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
