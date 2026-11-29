/* Revierte 202611291710: borra los delitos del COIP que ninguna evaluación usa, reactiva los
   tipos anteriores y vuelve a dos categorías. Falla si alguna evaluación usa un delito Alto. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57531, 'Falta confirmar la base destino (antecedentes COIP).', 1;

BEGIN TRANSACTION;
-- RiesgoClienteAntecedente puede no existir aún: se consulta solo si está
IF OBJECT_ID(N'Clientes.RiesgoClienteAntecedente', N'U') IS NULL
    DELETE t FROM Catalogo.TipoAntecedente AS t
    WHERE t.GrupoCOIP IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM Clientes.RiesgoCliente AS r WHERE r.IdTipoAntecedente = t.IdTipoAntecedente);
ELSE
    EXEC sys.sp_executesql N'DELETE t FROM Catalogo.TipoAntecedente AS t
    WHERE t.GrupoCOIP IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM Clientes.RiesgoCliente AS r WHERE r.IdTipoAntecedente = t.IdTipoAntecedente)
      AND NOT EXISTS (SELECT 1 FROM Clientes.RiesgoClienteAntecedente AS a WHERE a.IdTipoAntecedente = t.IdTipoAntecedente);';
UPDATE Catalogo.TipoAntecedente SET Estado = 'Activo' WHERE GrupoCOIP IS NULL;
IF EXISTS (SELECT 1 FROM Catalogo.TipoAntecedente WHERE Categoria = 'Alto')
    THROW 57531, 'Hay evaluaciones con antecedentes de categoría Alto: no se puede revertir.', 1;
ALTER TABLE Catalogo.TipoAntecedente DROP CONSTRAINT CK_TipoAntecedente_Categoria;
ALTER TABLE Catalogo.TipoAntecedente ADD CONSTRAINT CK_TipoAntecedente_Categoria
    CHECK (Categoria IN ('Critico', 'EnRevision'));
COMMIT TRANSACTION;
GO
