-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Sistema.Tarea', N'U') IS NULL
    THROW 57953, N'Se requiere el catalogo de tareas.', 1;

-- Sin historial se retira; con ejecuciones o ajustes de una entidad se conserva inactiva
DELETE t FROM Sistema.Tarea AS t
WHERE t.Codigo = 'SIS_ARCHIVOS_PROGRAMADOS'
  AND NOT EXISTS (SELECT 1 FROM Sistema.TareaEjecucion AS e WHERE e.Codigo = t.Codigo)
  AND NOT EXISTS (SELECT 1 FROM Sistema.TareaEntidad AS p WHERE p.Codigo = t.Codigo);
UPDATE Sistema.Tarea SET Estado = 'I' WHERE Codigo = 'SIS_ARCHIVOS_PROGRAMADOS';
