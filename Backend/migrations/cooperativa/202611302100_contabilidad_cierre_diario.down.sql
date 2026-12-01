/* E4-06 (#384), PR 1 · Retira el estado del día contable solo si ningún día se cerró. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57850, 'Confirme la base destino (estado del dia contable E4-06).', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Contabilidad.CierreDiario', N'U') IS NOT NULL
   AND EXISTS (SELECT 1 FROM Contabilidad.CierreDiario WITH (UPDLOCK, HOLDLOCK))
    THROW 57850, 'Hay dias en cierre o cerrados. Se conserva el historico.', 1;

DROP TRIGGER IF EXISTS Contabilidad.trg_AsientoContable_DiaCerrado;
DROP FUNCTION IF EXISTS Contabilidad.fn_FechaModificable;
DROP TABLE IF EXISTS Contabilidad.CierreDiario;
COMMIT TRANSACTION;
