/* Devuelve el respaldo en la cooperativa 1 de 202612251201. */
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
        + N' DEFAULT (ISNULL(CONVERT(smallint, SESSION_CONTEXT(N''IdEntidad'')), 1)) FOR IdEntidad;'
        + N' EXEC sys.sp_dropextendedproperty @name=N''ais_default_respaldo'', @level0type=N''SCHEMA'', @level0name=N''' + s.name + N''', @level1type=N''TABLE'', @level1name=N''' + t.name + N''';'), N'')
    FROM sys.tables AS t
    JOIN sys.schemas AS s ON s.schema_id = t.schema_id
    JOIN sys.columns AS c ON c.object_id = t.object_id AND c.name = N'IdEntidad'
    JOIN sys.default_constraints AS d ON d.object_id = c.default_object_id
    JOIN sys.extended_properties AS e ON e.class = 1 AND e.major_id = t.object_id
        AND e.minor_id = 0 AND e.name = N'ais_default_respaldo'
    WHERE d.definition NOT LIKE N'%isnull%');
EXEC sys.sp_executesql @sql;
COMMIT;
