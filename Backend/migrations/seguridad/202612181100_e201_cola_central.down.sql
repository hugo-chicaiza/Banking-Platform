SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 56423,'Confirme la base destino.',1;
BEGIN TRANSACTION;
IF EXISTS(SELECT 1 FROM Seguridad.SolicitudAprobacion WITH(UPDLOCK,HOLDLOCK)
          WHERE CodigoTransaccion='CON-CORTE-E201' AND EnCurso=1)
 THROW 56423,'Resuelva antes las solicitudes en curso.',1;
UPDATE Seguridad.TransaccionesInterfaz SET Estado='I' WHERE CodigoTransaccion='CON-CORTE-E201';
COMMIT;
