SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 58250,N'Confirme la base destino interbancaria.',1;
BEGIN TRANSACTION;
IF NOT EXISTS(SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH(UPDLOCK,HOLDLOCK) WHERE CodigoTransaccion='TIB-RESOLUCION')
    INSERT Seguridad.TransaccionesInterfaz
        (CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion)
    VALUES ('TIB-RESOLUCION',N'Resolver transferencia recibida en tránsito','Interbancarias','cooperativa',
            N'["CONTADOR","SUPERVISOR"]','tib-recibidas:aprobar');
ELSE IF EXISTS(SELECT 1 FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='TIB-RESOLUCION'
       AND (Modulo<>'Interbancarias' OR BaseObjetivo<>'cooperativa' OR EsSensible<>1
            OR RolesEjecucion<>N'["CONTADOR","SUPERVISOR"]' OR PermisoAprobacion<>'tib-recibidas:aprobar'))
    THROW 58253,N'Operación interbancaria incompatible.',1;
IF NOT EXISTS(SELECT 1 FROM Sistema.Tarea WITH(UPDLOCK,HOLDLOCK) WHERE Codigo='TIB_CONCILIACION_TRANSITO')
    INSERT Sistema.Tarea(Codigo,Descripcion,Modulo,Programacion,PermiteManual,Estado)
    VALUES ('TIB_CONCILIACION_TRANSITO',N'Conciliar tránsito interbancario en días cerrados',
            'Interbancarias','cada quince minutos',0,'A');
ELSE IF EXISTS(SELECT 1 FROM Sistema.Tarea WHERE Codigo='TIB_CONCILIACION_TRANSITO'
               AND (Modulo<>'Interbancarias' OR PermiteManual<>0))
    THROW 58253,N'Tarea interbancaria incompatible.',1;
COMMIT TRANSACTION;
