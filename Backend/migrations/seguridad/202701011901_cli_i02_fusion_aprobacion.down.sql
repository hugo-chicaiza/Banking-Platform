-- multientidad: una-vez
/* #933 · Retira la operación y el evento; con historial se conservan inactivos. Repetible. */
SET XACT_ABORT ON;
SET NOCOUNT ON;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58459, N'Confirme SeguridadDB como destino.', 1;
BEGIN TRANSACTION;
/* Con el aislamiento activo no se ven las solicitudes ni la bitácora de otra cooperativa: no se
   borra nada. */
IF NOT EXISTS (SELECT 1 FROM sys.security_policies WHERE is_enabled=1)
BEGIN
    DELETE FROM Seguridad.TransaccionesInterfaz
    WHERE CodigoTransaccion='CLI-FUSION'
      AND NOT EXISTS (SELECT 1 FROM Seguridad.SolicitudAprobacion WHERE CodigoTransaccion='CLI-FUSION');
    DELETE t FROM Auditoria.TipoEvento AS t
    WHERE t.CodigoEvento='CLI_FUSION'
      AND NOT EXISTS (SELECT 1 FROM Auditoria.vw_Bitacora AS a
                      WHERE COALESCE(a.CodigoEvento,a.NombreAccion)=t.CodigoEvento);
END;
UPDATE Seguridad.TransaccionesInterfaz SET Estado='I' WHERE CodigoTransaccion='CLI-FUSION';
UPDATE Auditoria.TipoEvento SET Estado='I' WHERE CodigoEvento='CLI_FUSION';
COMMIT TRANSACTION;
