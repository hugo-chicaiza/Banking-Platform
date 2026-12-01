SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57711, 'Falta confirmar la base destino de E1-11.', 1;
-- Revertir la aplicacion conserva catalogo, cobertura, limites e historial auditable.
-- La estructura aditiva es compatible con la version anterior.
