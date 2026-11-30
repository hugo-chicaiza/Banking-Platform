SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57621, 'Confirme la base Cooperativa para E9-02.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Credito.SituacionFinanciera WITH (UPDLOCK,HOLDLOCK) WHERE IdPeticion IS NOT NULL)
   OR EXISTS (SELECT 1 FROM Auditoria.EventoPendiente WITH (UPDLOCK,HOLDLOCK)
              WHERE CodigoEvento IN ('CRE_SITUACION','CRE_DATO_FINANCIERO_LEIDO'))
    THROW 57621, 'E9-02 ya tiene declaraciones o evidencia y no se puede retirar.', 1;
DROP INDEX IF EXISTS UX_SituacionFinanciera_Peticion ON Credito.SituacionFinanciera;
ALTER TABLE Credito.SituacionFinanciera DROP COLUMN CapacidadPago, VigenteHasta, IdPeticion;
/* La vigencia parametrica puede haber sido configurada antes; conservarla. */
COMMIT TRANSACTION;
