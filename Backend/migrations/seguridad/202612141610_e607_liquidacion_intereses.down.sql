SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57730, 'Confirme la base destino de E6-07.', 1;
BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Seguridad.SolicitudAprobacion WHERE CodigoTransaccion='CTA-LIQ-INTERES')
    THROW 57730, 'Conserve el catálogo y el historial de liquidaciones de intereses.',1;
DELETE FROM Seguridad.TransaccionesInterfaz
WHERE CodigoTransaccion='CTA-LIQ-INTERES'
  AND NombreTransaccion=N'Liquidar intereses antes del cierre'
  AND PermisoAprobacion='cuentas:aprobar';
COMMIT TRANSACTION;
