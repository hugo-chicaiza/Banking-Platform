-- multientidad: una-vez
/* Retira los requisitos por producto de CLI-I05 (#947) solo si ninguna entidad los usa. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 58730, N'Confirme CooperativaDB como destino.', 1;
IF OBJECT_ID(N'ProductosFinancieros.SubProductoRequisito',N'U') IS NULL RETURN;

BEGIN TRY
BEGIN TRANSACTION;
-- Se retiran los predicados dentro de la transaccion para contar los registros de todas
-- las entidades. Un rechazo restaura la politica.
EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_ProductosFinancieros
    DROP FILTER PREDICATE ON ProductosFinancieros.SubProductoRequisito,
    DROP BLOCK PREDICATE ON ProductosFinancieros.SubProductoRequisito;');
EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
    DROP FILTER PREDICATE ON Clientes.ExcepcionRequisito,
    DROP BLOCK PREDICATE ON Clientes.ExcepcionRequisito;');
IF EXISTS (SELECT 1 FROM ProductosFinancieros.SubProductoRequisito)
   OR EXISTS (SELECT 1 FROM Clientes.ExcepcionRequisito)
    THROW 58733, N'La reversion eliminaria requisitos o excepciones registrados.', 1;
DROP TABLE Clientes.ExcepcionRequisito;
DROP TABLE ProductosFinancieros.SubProductoRequisito;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
