-- multientidad: una-vez
/* Retira los tipos propios de PAR-I04 (#872) solo si ninguna entidad registro alguno. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 58720, N'Confirme CooperativaDB como destino.', 1;
IF OBJECT_ID(N'Transacciones.TipoTransaccionEntidad',N'U') IS NULL RETURN;

BEGIN TRY
BEGIN TRANSACTION;
-- Se retiran los predicados dentro de la transaccion para contar los registros de todas
-- las entidades. Un rechazo restaura la politica.
EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Transacciones
    DROP FILTER PREDICATE ON Transacciones.TransaccionTipoEntidad,
    DROP BLOCK PREDICATE ON Transacciones.TransaccionTipoEntidad,
    DROP FILTER PREDICATE ON Transacciones.TipoTransaccionEntidadSubProducto,
    DROP BLOCK PREDICATE ON Transacciones.TipoTransaccionEntidadSubProducto,
    DROP FILTER PREDICATE ON Transacciones.TipoTransaccionEntidadCanal,
    DROP BLOCK PREDICATE ON Transacciones.TipoTransaccionEntidadCanal,
    DROP FILTER PREDICATE ON Transacciones.TipoTransaccionEntidad,
    DROP BLOCK PREDICATE ON Transacciones.TipoTransaccionEntidad;');
IF EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionEntidad)
    THROW 58723, N'La reversion eliminaria tipos de transaccion registrados.', 1;
DROP TABLE Transacciones.TransaccionTipoEntidad;
DROP TABLE Transacciones.TipoTransaccionEntidadSubProducto;
DROP TABLE Transacciones.TipoTransaccionEntidadCanal;
DROP TABLE Transacciones.TipoTransaccionEntidad;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
