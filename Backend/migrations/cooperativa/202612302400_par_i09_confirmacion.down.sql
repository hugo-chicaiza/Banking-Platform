/* Solo retira lo que todavía no se usó. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57954, N'Confirme la base destino.', 1;
IF EXISTS (SELECT 1 FROM Transacciones.Transaccion WHERE TipoTransaccion = 'Saldo_Apertura')
    THROW 57954, N'Hay saldos de apertura registrados: no se puede revertir.', 1;
BEGIN TRANSACTION;
DELETE Transacciones.TipoTransaccionCanal WHERE CodigoTipo = 'Saldo_Apertura';
DELETE Transacciones.TipoTransaccion WHERE CodigoTipo = 'Saldo_Apertura';
DELETE t FROM Contabilidad.TiposAsiento AS t WHERE t.Codigo = 'APERTURA_ABSORCION'
  AND NOT EXISTS (SELECT 1 FROM Contabilidad.AsientoContable AS a
                  WHERE a.IdTipoAsiento = t.IdTipoAsiento);
COMMIT TRANSACTION;
