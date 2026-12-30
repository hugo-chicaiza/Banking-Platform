-- multientidad: por-entidad
/* #931 · Suelta el enlace de los garantes externos: con su documento se puede rehacer. Después
   de unir fichas ya no, porque el enlace apunta a la principal. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58440, N'Confirme la base destino de CLI-I02.', 1;
DECLARE @entidad smallint = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'));
IF @entidad IS NULL
    THROW 58440, N'Falta la entidad de la migracion.', 1;
BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Clientes.PersonaFusion WITH (UPDLOCK, HOLDLOCK) WHERE IdEntidad = @entidad)
    THROW 58444, N'Hay fichas unidas; su historia no se descarta.', 1;
UPDATE Credito.Garante SET IdCliente = NULL
WHERE IdEntidad = @entidad AND EsExterno = 1 AND IdCliente IS NOT NULL;
COMMIT TRANSACTION;
