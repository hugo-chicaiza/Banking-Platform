SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57955, 'Confirme la base de seguridad (absorcion PAR-I09).', 1;
-- Se desactiva: las solicitudes ya creadas la referencian
UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'I'
WHERE CodigoTransaccion = 'PAR-ABSORCION';
