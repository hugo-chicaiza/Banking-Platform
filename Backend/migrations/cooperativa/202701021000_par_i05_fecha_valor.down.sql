-- multientidad: una-vez
/* Retira la fecha valor de los reversos (#876) solo si ninguna entidad la uso. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 58730, N'Confirme CooperativaDB como destino.', 1;
IF OBJECT_ID(N'Transacciones.ReversoFechaValor',N'U') IS NULL RETURN;

BEGIN TRY
BEGIN TRANSACTION;
-- Se retiran los predicados dentro de la transaccion para contar los registros de todas
-- las entidades. Un rechazo restaura la politica.
EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Cuentas
    DROP FILTER PREDICATE ON Cuentas.InteresAjusteDia,
    DROP BLOCK PREDICATE ON Cuentas.InteresAjusteDia,
    DROP FILTER PREDICATE ON Cuentas.InteresAjuste,
    DROP BLOCK PREDICATE ON Cuentas.InteresAjuste;');
EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Transacciones
    DROP FILTER PREDICATE ON Transacciones.ReversoFechaValor,
    DROP BLOCK PREDICATE ON Transacciones.ReversoFechaValor;');
IF EXISTS (SELECT 1 FROM Transacciones.ReversoFechaValor)
    THROW 58733, N'La reversion eliminaria reversos con fecha valor registrados.', 1;
DROP TABLE Cuentas.InteresAjusteDia;
DROP TABLE Cuentas.InteresAjuste;
DROP TABLE Transacciones.ReversoFechaValor;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
