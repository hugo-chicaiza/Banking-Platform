-- multientidad: una-vez
/* #931 · Retira el registro de fichas unidas si está vacío y la clave del garante. La unicidad
   del documento se conserva. Antes se revierte 202612301301 en cada entidad. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58440, N'Confirme la base destino de CLI-I02.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Clientes.PersonaFusion', N'U') IS NOT NULL
BEGIN
    -- Sin los predicados se ven las filas de todas las entidades; si hay alguna, todo se revierte
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        DROP FILTER PREDICATE ON Clientes.PersonaFusion,
        DROP BLOCK PREDICATE ON Clientes.PersonaFusion;');
    IF EXISTS (SELECT 1 FROM Clientes.PersonaFusion WITH (TABLOCKX, HOLDLOCK))
        THROW 58444, N'Hay fichas unidas; su historia no se descarta.', 1;
    DROP TABLE Clientes.PersonaFusion;
END;
ALTER TABLE Credito.Garante DROP CONSTRAINT IF EXISTS FK_Garante_FichaCliente;
COMMIT TRANSACTION;
