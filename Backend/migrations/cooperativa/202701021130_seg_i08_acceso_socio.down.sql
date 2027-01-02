-- multientidad: una-vez
-- CooperativaDB. Los instantes del canal se expresan en segundos Unix UTC.
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 58180, N'Confirme la base destino de SEG-I08.', 1;
IF COL_LENGTH(N'Clientes.Cliente',N'IdEntidad') IS NULL OR NOT EXISTS (
    SELECT 1 FROM sys.security_policies
    WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Clientes') AND is_enabled=1
)
    THROW 58181, N'Falta el aislamiento de Clientes en CooperativaDB.', 1;
BEGIN TRY
BEGIN TRANSACTION;

-- La vista de particiones incluye filas que el filtro de la sesion ocultaria.
IF EXISTS (SELECT 1 FROM sys.partitions
    WHERE index_id IN (0,1) AND rows > 0 AND object_id IN (
        OBJECT_ID(N'Clientes.SocioAcceso'),
        OBJECT_ID(N'Clientes.SocioClaveAnterior'),
        OBJECT_ID(N'Clientes.SocioDispositivo'),
        OBJECT_ID(N'Clientes.SocioRestriccion'),
        OBJECT_ID(N'Clientes.SocioReto'),
        OBJECT_ID(N'Clientes.SocioEvento')))
    THROW 58182, N'Hay datos de socios. Conserve su historial antes de revertir.', 1;

IF OBJECT_ID(N'Clientes.SocioEvento', N'U') IS NOT NULL
BEGIN
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        DROP FILTER PREDICATE ON Clientes.SocioEvento,
        DROP BLOCK PREDICATE ON Clientes.SocioEvento;');
    DROP TABLE Clientes.SocioEvento;
END;

IF OBJECT_ID(N'Clientes.SocioReto', N'U') IS NOT NULL
BEGIN
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        DROP FILTER PREDICATE ON Clientes.SocioReto,
        DROP BLOCK PREDICATE ON Clientes.SocioReto;');
    DROP TABLE Clientes.SocioReto;
END;

IF OBJECT_ID(N'Clientes.SocioRestriccion', N'U') IS NOT NULL
BEGIN
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        DROP FILTER PREDICATE ON Clientes.SocioRestriccion,
        DROP BLOCK PREDICATE ON Clientes.SocioRestriccion;');
    DROP TABLE Clientes.SocioRestriccion;
END;

IF OBJECT_ID(N'Clientes.SocioDispositivo', N'U') IS NOT NULL
BEGIN
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        DROP FILTER PREDICATE ON Clientes.SocioDispositivo,
        DROP BLOCK PREDICATE ON Clientes.SocioDispositivo;');
    DROP TABLE Clientes.SocioDispositivo;
END;

IF OBJECT_ID(N'Clientes.SocioClaveAnterior', N'U') IS NOT NULL
BEGIN
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        DROP FILTER PREDICATE ON Clientes.SocioClaveAnterior,
        DROP BLOCK PREDICATE ON Clientes.SocioClaveAnterior;');
    DROP TABLE Clientes.SocioClaveAnterior;
END;

IF OBJECT_ID(N'Clientes.SocioAcceso', N'U') IS NOT NULL
BEGIN
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        DROP FILTER PREDICATE ON Clientes.SocioAcceso,
        DROP BLOCK PREDICATE ON Clientes.SocioAcceso;');
    DROP TABLE Clientes.SocioAcceso;
END;
DROP INDEX IF EXISTS UX_SegI08_ClienteEntidad ON Clientes.Cliente;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
