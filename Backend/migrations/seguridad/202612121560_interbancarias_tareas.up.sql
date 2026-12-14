SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 58230,N'Confirme la base destino interbancaria.',1;
BEGIN TRANSACTION;
DECLARE @Tareas table (
    Codigo varchar(40) COLLATE DATABASE_DEFAULT PRIMARY KEY,
    Descripcion nvarchar(150) COLLATE DATABASE_DEFAULT,
    Programacion varchar(80) COLLATE DATABASE_DEFAULT
);
INSERT @Tareas VALUES
    ('TIB_RESULTADOS',N'Aplicación y recuperación de resultados interbancarios','cada minuto'),
    ('TIB_RECORDATORIO_NO_ENVIADAS',N'Recordatorio auditable de órdenes aprobadas no enviadas','cada cinco minutos'),
    ('TIB_CONCILIACION',N'Conciliación de días contables cerrados desde la noche siguiente','cada quince minutos');
IF EXISTS (SELECT 1 FROM Sistema.Tarea t WITH(UPDLOCK,HOLDLOCK) JOIN @Tareas x ON t.Codigo=x.Codigo
           WHERE t.Modulo<>'Interbancarias' OR t.PermiteManual<>0)
    THROW 58231,N'Tarea interbancaria incompatible.',1;
INSERT Sistema.Tarea(Codigo,Descripcion,Modulo,Programacion,PermiteManual,Estado)
SELECT x.Codigo,x.Descripcion,'Interbancarias',x.Programacion,0,'A'
FROM @Tareas x WHERE NOT EXISTS(SELECT 1 FROM Sistema.Tarea t WITH(UPDLOCK,HOLDLOCK) WHERE t.Codigo=x.Codigo);
COMMIT TRANSACTION;
