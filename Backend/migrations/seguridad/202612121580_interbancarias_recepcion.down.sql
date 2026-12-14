SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 58240,N'Confirme la base destino interbancaria.',1;
BEGIN TRANSACTION;
IF EXISTS(SELECT 1 FROM Seguridad.SolicitudAprobacion WITH(UPDLOCK,HOLDLOCK) WHERE CodigoTransaccion='TIB-LOTE')
    THROW 58245,N'La reversión eliminaría el catálogo de solicitudes con historial.',1;
DELETE Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='TIB-LOTE' AND Modulo='Interbancarias';
COMMIT TRANSACTION;
