/* Reversa: quita el catálogo y el tope del ATM si no hay transferencias ATM registradas. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57610,'Falta confirmar la base destino de E10.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57610,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Transacciones.Transaccion t JOIN Canal.Canal c ON c.IdCanal = t.IdCanal
           WHERE c.CodigoCanal = 'ATM' AND t.TipoTransaccion = 'Transferencia_Enviada')
 THROW 57612,'Hay transferencias ATM registradas.',1;
DELETE l FROM Parametros.LimiteOperacion l JOIN Canal.Canal c ON c.IdCanal = l.IdCanal
 WHERE c.CodigoCanal = 'ATM' AND l.CodigoTipoTransaccion = 'Transferencia_Enviada';
DELETE t FROM Transacciones.TipoTransaccionCanal t JOIN Canal.Canal c ON c.IdCanal = t.IdCanal
 WHERE c.CodigoCanal = 'ATM' AND t.CodigoTipo IN ('Transferencia_Enviada','Transferencia_Recibida');
COMMIT TRANSACTION;
