/* Retira el catálogo de E7-16 solo si no hay plantilla, fila de canal ni transacciones. Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57716,N'Falta confirmar la base destino de E7-16.',1;
BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal WITH(UPDLOCK,HOLDLOCK) WHERE CodigoTipo='Ejecucion_Retencion')
   OR EXISTS (SELECT 1 FROM Transacciones.Transaccion WITH(UPDLOCK,HOLDLOCK) WHERE TipoTransaccion='Ejecucion_Retencion')
   OR EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsiento p WITH(UPDLOCK,HOLDLOCK)
              JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento=p.IdTipoAsiento
              WHERE p.CodigoPlantilla='CUENTAS_RETENCION_PAGO' OR t.Codigo='CUENTAS_RETENCION_PAGO')
    THROW 57716,N'E7-16 ya tiene configuración o movimientos: no se retira.',1;
DELETE FROM Transacciones.TipoTransaccion WHERE CodigoTipo='Ejecucion_Retencion';
DELETE FROM Contabilidad.ConceptoContable WHERE CodigoConcepto='CUENTAS_RETENCION_PAGO'
  AND NOT EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsiento p WHERE p.IdConceptoContable=ConceptoContable.IdConceptoContable);
DELETE FROM Contabilidad.TiposAsiento WHERE Codigo='CUENTAS_RETENCION_PAGO';
COMMIT;
