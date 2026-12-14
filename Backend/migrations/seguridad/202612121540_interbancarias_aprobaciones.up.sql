SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 58220,N'Confirme la base destino interbancaria.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Seguridad.InterbancariaCorrelacion',N'U') IS NULL OR OBJECT_ID(N'Sistema.Tarea',N'U') IS NULL
    THROW 58221,N'Falta infraestructura de aprobación y tareas.',1;
DECLARE @Operaciones table (
    Codigo varchar(20) COLLATE Latin1_General_100_BIN2 PRIMARY KEY,
    Nombre nvarchar(100) COLLATE DATABASE_DEFAULT,
    Permiso varchar(100) COLLATE Latin1_General_100_BIN2
);
INSERT @Operaciones VALUES ('TIB-MONETARIA',N'Autorizar débito interbancario','tib-monetaria:aprobar'),
                           ('TIB-ORDEN',N'Decidir orden interbancaria saliente','tib-orden:aprobar');
IF EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz a WITH(UPDLOCK,HOLDLOCK)
           JOIN @Operaciones x ON a.CodigoTransaccion COLLATE Latin1_General_100_BIN2=x.Codigo
           WHERE a.Modulo<>'Interbancarias' OR a.BaseObjetivo<>'cooperativa'
             OR a.RolesEjecucion<>N'["ASESOR","CAJERO"]'
             OR a.PermisoAprobacion COLLATE Latin1_General_100_BIN2<>x.Permiso COLLATE Latin1_General_100_BIN2
             OR a.EsSensible<>1)
    THROW 58221,N'Operación de aprobación incompatible.',1;
INSERT Seguridad.TransaccionesInterfaz(CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion)
SELECT x.Codigo,x.Nombre,'Interbancarias','cooperativa',N'["ASESOR","CAJERO"]',x.Permiso
FROM @Operaciones x WHERE NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz a WITH(UPDLOCK,HOLDLOCK)
                                     WHERE a.CodigoTransaccion COLLATE Latin1_General_100_BIN2=x.Codigo);
IF NOT EXISTS (SELECT 1 FROM Sistema.Tarea WITH(UPDLOCK,HOLDLOCK) WHERE Codigo='TIB_RECUPERACION')
    INSERT Sistema.Tarea(Codigo,Descripcion,Modulo,Programacion,PermiteManual,Estado)
    VALUES ('TIB_RECUPERACION',N'Publicación y recuperación de órdenes interbancarias','Interbancarias','cada minuto',0,'A');
ELSE IF EXISTS (SELECT 1 FROM Sistema.Tarea WHERE Codigo='TIB_RECUPERACION' AND Modulo<>'Interbancarias')
    THROW 58221,N'Tarea interbancaria incompatible.',1;
COMMIT TRANSACTION;
