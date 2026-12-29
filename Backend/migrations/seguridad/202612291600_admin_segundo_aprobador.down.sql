-- multientidad: una-vez
/* Reversion: lo ya usado no se borra, se desactiva. Repetible. */
/* Antes de revertir: rechazar o cancelar las solicitudes abiertas de SEG-ADMIN-ROL y
   SEG-ADMIN-ALTA y esperar el cierre de las aprobadas. Sin la operacion activa no se resuelven. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58070, N'Confirme SeguridadDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;

/* Con el aislamiento activo no se ven las solicitudes de otra cooperativa: no se borra */
IF NOT EXISTS (SELECT 1 FROM sys.security_policies WHERE is_enabled = 1)
    DELETE t FROM Seguridad.TransaccionesInterfaz AS t
    WHERE t.CodigoTransaccion IN ('SEG-ADMIN-ROL', 'SEG-ADMIN-ALTA')
      AND NOT EXISTS (SELECT 1 FROM Seguridad.SolicitudAprobacion AS s WITH (UPDLOCK, HOLDLOCK)
                      WHERE s.CodigoTransaccion = t.CodigoTransaccion);
UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'I'
WHERE CodigoTransaccion IN ('SEG-ADMIN-ROL', 'SEG-ADMIN-ALTA');

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
