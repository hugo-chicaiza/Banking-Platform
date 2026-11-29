/* Revierte 202611291700. Solo se puede si ningún cliente usa una actividad CIIU: las 9
   actividades anteriores que se borraron no se recuperan (se cargan de nuevo a mano). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57530, 'Falta confirmar la base destino (actividades CIIU).', 1;
IF EXISTS (SELECT 1 FROM Clientes.Cliente AS c
           JOIN Catalogo.ActividadEconomica AS a ON a.IdActividadEconomica = c.IdActividadEconomica
           WHERE a.Nivel IS NOT NULL)
    THROW 57530, 'Hay clientes con actividades CIIU: reasígnalos antes de revertir.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_ActividadEconomica_Padre_Descripcion')
    DROP INDEX UX_ActividadEconomica_Padre_Descripcion ON Catalogo.ActividadEconomica;
IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_ActividadEconomica_Codigo_Version')
    DROP INDEX UX_ActividadEconomica_Codigo_Version ON Catalogo.ActividadEconomica;
IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_ActividadEconomica_Nivel')
    ALTER TABLE Catalogo.ActividadEconomica DROP CONSTRAINT CK_ActividadEconomica_Nivel;
IF EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = N'FK_ActividadEconomica_Padre')
    ALTER TABLE Catalogo.ActividadEconomica DROP CONSTRAINT FK_ActividadEconomica_Padre;
DELETE FROM Catalogo.ActividadEconomica WHERE Nivel = 2;
DELETE FROM Catalogo.ActividadEconomica WHERE Nivel = 1;
UPDATE Catalogo.ActividadEconomica SET Estado = 'A' WHERE Nivel IS NULL;
ALTER TABLE Catalogo.ActividadEconomica DROP COLUMN CodigoCIIU, Nivel, IdActividadPadre, VersionCIIU;
ALTER TABLE Catalogo.ActividadEconomica ADD CONSTRAINT UQ_ActividadEconomica_Descripcion UNIQUE (Descripcion);
COMMIT TRANSACTION;
