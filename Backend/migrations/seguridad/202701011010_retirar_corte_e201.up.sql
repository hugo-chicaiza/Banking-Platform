-- multientidad: una-vez
/* Retiro del corte contable E2-01: SeguridadDB. Desactiva CON-CORTE-E201 en la cola de
   aprobaciones; las solicitudes historicas se conservan. No aplicar con una en curso.
   Repetible. Reversion: .down.sql. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57977, N'Confirme la base de seguridad.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Seguridad.SolicitudAprobacion WITH (UPDLOCK, HOLDLOCK)
           WHERE CodigoTransaccion = 'CON-CORTE-E201' AND EnCurso = 1)
    THROW 57978, N'Hay solicitudes del corte E2-01 en curso: resuelvalas antes.', 1;
UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'I'
WHERE CodigoTransaccion = 'CON-CORTE-E201' AND Estado = 'A';
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
