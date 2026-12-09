/* Retira las dos filas SIS de crédito. Se niega si están habilitadas, si cambiaron o si ya
   hay transacciones (completadas o rechazadas). Solo fuera de producción. Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57960,N'Confirme la base destino del catálogo SIS de créditos.',1;

BEGIN TRANSACTION;

DECLARE @sis int=(SELECT IdCanal FROM Canal.Canal WITH (UPDLOCK,HOLDLOCK) WHERE CodigoCanal='SIS');

-- Primero se bloquea el catálogo: ninguna operación nueva puede leerlo mientras se revisa.
IF EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccionCanal t WITH (UPDLOCK,HOLDLOCK)
    WHERE t.IdCanal=@sis AND t.CodigoTipo IN ('Desembolso_Credito','Pago_Credito')
      AND (t.Permitido<>0 OR t.CodigoMovimientoCaja IS NOT NULL OR t.PrefijoComprobante IS NULL
           OR NOT (
               (t.CodigoTipo='Desembolso_Credito' AND t.CodigoProcesamiento='280000'
                AND t.CodigoTipoAsiento='CREDITO_DESEMBOLSO_CUENTA' AND t.PrefijoComprobante='DES')
            OR (t.CodigoTipo='Pago_Credito' AND t.CodigoProcesamiento='500000'
                AND t.CodigoTipoAsiento='CREDITO_PAGO' AND t.PrefijoComprobante='PCR')))
)
    THROW 57960,N'La configuración SIS de crédito está habilitada o cambió: no se retira.',1;

IF EXISTS (SELECT 1 FROM Transacciones.Transaccion WITH (UPDLOCK,HOLDLOCK)
           WHERE IdCanal=@sis AND TipoTransaccion IN ('Desembolso_Credito','Pago_Credito'))
    THROW 57960,N'Existen transacciones SIS de crédito: no se retira su configuración.',1;

DELETE Transacciones.TipoTransaccionCanal
WHERE IdCanal=@sis AND CodigoTipo IN ('Desembolso_Credito','Pago_Credito');

COMMIT TRANSACTION;
