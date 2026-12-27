-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Caja.AtencionSocio', N'U') IS NOT NULL
BEGIN
    -- Validar todas las entidades bajo bloqueo de esquema.
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Caja
        DROP FILTER PREDICATE ON Caja.AtencionSocio,
        DROP BLOCK PREDICATE ON Caja.AtencionSocio;');
    IF EXISTS (SELECT 1 FROM Caja.AtencionSocio)
        THROW 57952, N'No se pueden descartar atenciones registradas.', 1;
    DROP TABLE Caja.AtencionSocio;
END;
COMMIT TRANSACTION;
