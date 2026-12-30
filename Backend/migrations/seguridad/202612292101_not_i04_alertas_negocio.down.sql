-- multientidad: una-vez
/* NOT-I04.1 y NOT-I04.2 (#848, #849) · Desactiva la tarea, la operación y los eventos. Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;

BEGIN TRANSACTION;
/* Lo ya usado no se borra: se desactiva. Con el aislamiento activo, la bitacora, las
   solicitudes y las ejecuciones de otra cooperativa no se ven: no se borra nada. */
IF NOT EXISTS (SELECT 1 FROM sys.security_policies WHERE is_enabled = 1)
BEGIN
    DELETE FROM Sistema.Tarea
    WHERE Codigo = 'NOT_EVALUAR_REGLAS'
      AND NOT EXISTS (SELECT 1 FROM Sistema.TareaEjecucion WHERE Codigo = 'NOT_EVALUAR_REGLAS')
      AND NOT EXISTS (SELECT 1 FROM Sistema.TareaEntidad WHERE Codigo = 'NOT_EVALUAR_REGLAS');
    DELETE FROM Seguridad.TransaccionesInterfaz
    WHERE CodigoTransaccion = 'NOT-REGLA-NEGOCIO'
      AND NOT EXISTS (SELECT 1 FROM Seguridad.SolicitudAprobacion
                      WHERE CodigoTransaccion = 'NOT-REGLA-NEGOCIO');
    DELETE t FROM Auditoria.TipoEvento AS t
    WHERE t.CodigoEvento IN ('NOT_REGLA_NEGOCIO_ACTUALIZADA', 'NOT_ALERTA_NEGOCIO_ACTUALIZADA')
      AND NOT EXISTS (SELECT 1 FROM Auditoria.vw_Bitacora AS a
                      WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = t.CodigoEvento);
END;
UPDATE Sistema.Tarea SET Estado = 'I' WHERE Codigo = 'NOT_EVALUAR_REGLAS';
UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'I' WHERE CodigoTransaccion = 'NOT-REGLA-NEGOCIO';
UPDATE Auditoria.TipoEvento SET Estado = 'I'
WHERE CodigoEvento IN ('NOT_REGLA_NEGOCIO_ACTUALIZADA', 'NOT_ALERTA_NEGOCIO_ACTUALIZADA');
COMMIT TRANSACTION;
