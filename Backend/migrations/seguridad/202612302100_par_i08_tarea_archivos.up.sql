/* PAR-I08.3 (#891) · Tarea que genera los archivos programados. Repetible. */
-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Sistema.Tarea', N'U') IS NULL
    THROW 57953, N'Se requiere el catalogo de tareas.', 1;

INSERT Sistema.Tarea (Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin, Estado)
SELECT v.Codigo, v.Descripcion, 'Sistema', 'cada 60 s', 1, 15, 'A'
FROM (VALUES
    ('SIS_ARCHIVOS_PROGRAMADOS', N'Genera y envía los archivos programados')
) v(Codigo, Descripcion)
WHERE NOT EXISTS (SELECT 1 FROM Sistema.Tarea WITH (UPDLOCK, HOLDLOCK)
                  WHERE Codigo = 'SIS_ARCHIVOS_PROGRAMADOS');
UPDATE Sistema.Tarea SET Estado = 'A' WHERE Codigo = 'SIS_ARCHIVOS_PROGRAMADOS' AND Estado <> 'A';
