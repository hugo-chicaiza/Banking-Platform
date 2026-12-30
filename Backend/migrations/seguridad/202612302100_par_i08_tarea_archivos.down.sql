-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Sistema.Tarea', N'U') IS NULL
    THROW 57953, N'Se requiere el catalogo de tareas.', 1;

-- Se conserva inactiva: puede tener historial de ejecuciones
UPDATE Sistema.Tarea SET Estado = 'I' WHERE Codigo = 'SIS_ARCHIVOS_PROGRAMADOS';
