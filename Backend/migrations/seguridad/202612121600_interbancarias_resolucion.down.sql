SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 58250,N'Confirme la base destino interbancaria.',1;
BEGIN TRANSACTION;
IF EXISTS(SELECT 1 FROM Seguridad.SolicitudAprobacion WITH(UPDLOCK,HOLDLOCK) WHERE CodigoTransaccion='TIB-RESOLUCION')
   OR EXISTS(SELECT 1 FROM Sistema.TareaEjecucion WITH(UPDLOCK,HOLDLOCK) WHERE Codigo='TIB_CONCILIACION_TRANSITO')
    THROW 58252,N'La reversión eliminaría el catálogo asociado a un historial.',1;
DELETE Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='TIB-RESOLUCION' AND Modulo='Interbancarias';
DELETE Sistema.Tarea WHERE Codigo='TIB_CONCILIACION_TRANSITO' AND Modulo='Interbancarias';
COMMIT TRANSACTION;
