/* "Puede impedir la vinculación" sale de la categoría (2026-11-29): un delito Crítico impide
   vincular al cliente; uno Alto pasa a la revisión del supervisor y no lo impide. La
   restricción evita que ambos datos se contradigan. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57532, 'Falta confirmar la base destino (antecedentes que impiden).', 1;

BEGIN TRANSACTION;
UPDATE Catalogo.TipoAntecedente
SET PuedeImpedirVinculacion = CASE WHEN Categoria = 'Critico' THEN 1 ELSE 0 END
WHERE PuedeImpedirVinculacion <> CASE WHEN Categoria = 'Critico' THEN 1 ELSE 0 END;
IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_TipoAntecedente_Impide')
    ALTER TABLE Catalogo.TipoAntecedente ADD CONSTRAINT CK_TipoAntecedente_Impide
        CHECK (PuedeImpedirVinculacion = CASE WHEN Categoria = 'Critico' THEN 1 ELSE 0 END);
COMMIT TRANSACTION;
