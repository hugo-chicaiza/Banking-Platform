SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57955, 'Confirme la base de seguridad (absorcion PAR-I09).', 1;
BEGIN TRANSACTION;
-- Con solicitudes ya creadas se desactiva; sin ellas se quita
UPDATE t SET Estado = 'I' FROM Seguridad.TransaccionesInterfaz AS t
WHERE t.CodigoTransaccion = 'PAR-ABSORCION' AND EXISTS (
    SELECT 1 FROM Seguridad.SolicitudAprobacion AS s
    WHERE s.CodigoTransaccion = t.CodigoTransaccion);
DELETE t FROM Seguridad.TransaccionesInterfaz AS t
WHERE t.CodigoTransaccion = 'PAR-ABSORCION' AND NOT EXISTS (
    SELECT 1 FROM Seguridad.SolicitudAprobacion AS s
    WHERE s.CodigoTransaccion = t.CodigoTransaccion);
COMMIT TRANSACTION;
