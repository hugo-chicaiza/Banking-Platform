/* Revierte 202611291720: "Puede impedir la vinculación" vuelve a ser independiente de la
   categoría (los valores quedan como están). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57532, 'Falta confirmar la base destino (antecedentes que impiden).', 1;

IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_TipoAntecedente_Impide')
    ALTER TABLE Catalogo.TipoAntecedente DROP CONSTRAINT CK_TipoAntecedente_Impide;
