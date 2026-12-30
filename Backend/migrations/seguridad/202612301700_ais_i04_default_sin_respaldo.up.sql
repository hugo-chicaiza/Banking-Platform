/* AIS-I04.1: sin cooperativa en la sesión, IdEntidad ya no cae en la 1. No cambia filas. Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57960, N'Confirme la base destino (scripts/sql/multientidad/confirmar_base.sql).', 1;

BEGIN TRANSACTION;
DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max),
        N'ALTER TABLE ' + QUOTENAME(s.name) + N'.' + QUOTENAME(t.name) + N' DROP CONSTRAINT ' + QUOTENAME(d.name)
        + N'; ALTER TABLE ' + QUOTENAME(s.name) + N'.' + QUOTENAME(t.name) + N' ADD CONSTRAINT ' + QUOTENAME(d.name)
        + N' DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N''IdEntidad''))) FOR IdEntidad;'
        + N' EXEC sys.sp_addextendedproperty @name=N''ais_default_respaldo'', @value=1, @level0type=N''SCHEMA'', @level0name=N''' + s.name + N''', @level1type=N''TABLE'', @level1name=N''' + t.name + N''';'), N'')
    FROM sys.tables AS t
    JOIN sys.schemas AS s ON s.schema_id = t.schema_id
    JOIN sys.columns AS c ON c.object_id = t.object_id AND c.name = N'IdEntidad'
    JOIN sys.default_constraints AS d ON d.object_id = c.default_object_id
    WHERE d.definition LIKE N'%isnull%session[_]context%');
EXEC sys.sp_executesql @sql;
COMMIT;
