/* Reversion: el DEFAULT de IdEntidad de las tablas Propia vuelve a 1. */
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
-- Con las políticas activas la comprobación de abajo no vería las filas de otra entidad
IF EXISTS (SELECT 1 FROM sys.security_policies WHERE is_enabled = 1)
    THROW 57998, N'Desactive las politicas de aislamiento antes de revertir.', 1;

DECLARE @guarda nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max),
        N'IF EXISTS (SELECT 1 FROM ' + QUOTENAME(s.name) + N'.' + QUOTENAME(t.name)
        + N' WHERE IdEntidad <> 1) THROW 57998, N''Hay datos de otra entidad: no se puede revertir.'', 1;'), N' ')
    FROM sys.tables AS t
    JOIN sys.schemas AS s ON s.schema_id = t.schema_id
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.major_id = t.object_id AND p.minor_id = 0 AND p.name = N'multientidad'
    JOIN sys.columns AS c ON c.object_id = t.object_id AND c.name = N'IdEntidad'
    WHERE CONVERT(nvarchar(40), p.value) = N'Propia');
EXEC sys.sp_executesql @guarda;

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max),
        N'ALTER TABLE ' + QUOTENAME(s.name) + N'.' + QUOTENAME(t.name) + N' DROP CONSTRAINT ' + QUOTENAME(d.name)
        + N'; ALTER TABLE ' + QUOTENAME(s.name) + N'.' + QUOTENAME(t.name) + N' ADD CONSTRAINT ' + QUOTENAME(d.name)
        + N' DEFAULT (1) FOR IdEntidad;'), N'')
    FROM sys.tables AS t
    JOIN sys.schemas AS s ON s.schema_id = t.schema_id
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.major_id = t.object_id AND p.minor_id = 0 AND p.name = N'multientidad'
    JOIN sys.columns AS c ON c.object_id = t.object_id AND c.name = N'IdEntidad'
    JOIN sys.default_constraints AS d ON d.object_id = c.default_object_id
    WHERE CONVERT(nvarchar(40), p.value) = N'Propia' AND LOWER(d.definition) LIKE N'%session[_]context%');
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
