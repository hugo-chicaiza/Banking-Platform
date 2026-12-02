SET XACT_ABORT ON;
DELETE Seguridad.TransaccionesInterfaz
WHERE CodigoTransaccion='CAJA-MONETARIA' AND BaseObjetivo='cooperativa'
  AND PermisoAprobacion='caja:aprobar-monetaria'
  AND NOT EXISTS (
    SELECT 1 FROM Seguridad.SolicitudAprobacion WHERE CodigoTransaccion='CAJA-MONETARIA'
  );
