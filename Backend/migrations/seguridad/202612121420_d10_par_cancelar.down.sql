/* D10 · Retira PAR-CANCELAR solo si nunca se uso. Conserva siempre las solicitudes, sus
   eventos, los comprobantes y la bitacora: si existe cualquier solicitud PAR-CANCELAR
   (pendiente, aprobada, en recuperacion, ejecutada, rechazada o fallida) se detiene.
   El evento PAR_VALOR_CANCELADO es anterior a D10 y no se toca. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57240, 'Confirme la base de seguridad (D10 PAR-CANCELAR).', 1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Seguridad.SolicitudAprobacion WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoTransaccion = 'PAR-CANCELAR'
)
   OR (OBJECT_ID(N'Seguridad.AprobacionAplicada', N'U') IS NOT NULL AND EXISTS (
    SELECT 1 FROM Seguridad.AprobacionAplicada WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoTransaccion = 'PAR-CANCELAR'
))
    THROW 57242, 'Existen solicitudes PAR-CANCELAR; se conserva su historial y la operacion.', 1;

DELETE FROM Seguridad.TransaccionesInterfaz
WHERE CodigoTransaccion = 'PAR-CANCELAR';
COMMIT TRANSACTION;
