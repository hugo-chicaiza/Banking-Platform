/* Tipos de antecedente según los delitos del COIP (2026-11-29): 26 delitos con su grupo del
   COIP y una categoría nueva, Alto, entre Critico y EnRevision.
     Critico    -> la evaluación sale Rechazada (riesgo Alto)
     Alto       -> Observada con riesgo Alto (revisión reforzada)
     EnRevision -> Observada con riesgo Medio
   Los tipos anteriores sin uso se borran; los que ya están en evaluaciones de riesgo quedan
   inactivos, porque esas evaluaciones son historia y no se reescriben. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57531, 'Falta confirmar la base destino (antecedentes COIP).', 1;
IF OBJECT_ID(N'Catalogo.TipoAntecedente', N'U') IS NULL
    THROW 57531, 'No existe Catalogo.TipoAntecedente.', 1;
IF COL_LENGTH(N'Catalogo.TipoAntecedente', N'GrupoCOIP') IS NULL
    ALTER TABLE Catalogo.TipoAntecedente ADD GrupoCOIP varchar(200) NULL;
GO

SET XACT_ABORT ON;
SET NOCOUNT ON;
IF EXISTS (SELECT 1 FROM Catalogo.TipoAntecedente WHERE GrupoCOIP IS NOT NULL)
    RETURN;  -- ya cargada

BEGIN TRANSACTION;

IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_TipoAntecedente_Categoria')
    ALTER TABLE Catalogo.TipoAntecedente DROP CONSTRAINT CK_TipoAntecedente_Categoria;
ALTER TABLE Catalogo.TipoAntecedente ADD CONSTRAINT CK_TipoAntecedente_Categoria
    CHECK (Categoria IN ('Critico', 'Alto', 'EnRevision'));

DECLARE @Catalogo TABLE (Orden int IDENTITY(1, 1), Nombre varchar(150) NOT NULL, GrupoCOIP varchar(200) NOT NULL, Categoria varchar(20) NOT NULL);
INSERT @Catalogo (Nombre, GrupoCOIP, Categoria) VALUES
('Peculado', 'Delitos contra la eficiencia de la administración pública', 'Critico'),
('Enriquecimiento ilícito', 'Delitos contra la eficiencia de la administración pública', 'Critico'),
('Cohecho', 'Delitos contra la eficiencia de la administración pública', 'Critico'),
('Concusión', 'Delitos contra la eficiencia de la administración pública', 'Critico'),
('Tráfico de influencias', 'Delitos contra la eficiencia de la administración pública', 'Alto'),
('Testaferrismo', 'Delitos contra la eficiencia de la administración pública', 'Critico'),
('Lavado de activos', 'Delitos económicos', 'Critico'),
('Omisión de control de lavado de activos', 'Delitos económicos', 'Alto'),
('Enriquecimiento privado no justificado', 'Delitos económicos', 'Critico'),
('Pánico económico', 'Delitos económicos', 'Alto'),
('Agiotaje', 'Delitos económicos', 'Alto'),
('Usura', 'Delitos económicos', 'Alto'),
('Divulgación de información financiera reservada', 'Delitos económicos', 'Alto'),
('Ocultamiento de información', 'Delitos económicos', 'Alto'),
('Falsedad de información financiera', 'Delitos económicos - Delitos contra el sistema financiero', 'Critico'),
('Captación ilegal de dinero', 'Delitos económicos - Delitos contra el sistema financiero', 'Critico'),
('Tráfico de moneda', 'Delitos contra el régimen monetario', 'Alto'),
('Producción, tenencia y tráfico de instrumentos destinados a la falsificación de moneda', 'Delitos contra el régimen monetario', 'Alto'),
('Falsificación de moneda y otros documentos', 'Delitos contra el régimen monetario', 'Critico'),
('Estafa', 'Delitos contra el derecho a la propiedad', 'Alto'),
('Abuso de confianza', 'Delitos contra el derecho a la propiedad', 'Alto'),
('Falsificación y uso de documento falso', 'Delitos contra la fe pública', 'Alto'),
('Delincuencia organizada', 'Delitos contra la seguridad pública', 'Critico'),
('Asociación ilícita', 'Delitos contra la seguridad pública', 'Critico'),
('Terrorismo', 'Terrorismo y su financiación', 'Critico'),
('Financiación del terrorismo', 'Terrorismo y su financiación', 'Critico');

-- Anteriores: se borran si ninguna evaluación las usa; si no, quedan inactivas
-- RiesgoClienteAntecedente puede no existir aún: se consulta solo si está
IF OBJECT_ID(N'Clientes.RiesgoClienteAntecedente', N'U') IS NULL
    DELETE t FROM Catalogo.TipoAntecedente AS t
    WHERE t.GrupoCOIP IS NULL
      AND NOT EXISTS (SELECT 1 FROM Clientes.RiesgoCliente AS r WHERE r.IdTipoAntecedente = t.IdTipoAntecedente);
ELSE
    EXEC sys.sp_executesql N'DELETE t FROM Catalogo.TipoAntecedente AS t
    WHERE t.GrupoCOIP IS NULL
      AND NOT EXISTS (SELECT 1 FROM Clientes.RiesgoCliente AS r WHERE r.IdTipoAntecedente = t.IdTipoAntecedente)
      AND NOT EXISTS (SELECT 1 FROM Clientes.RiesgoClienteAntecedente AS a WHERE a.IdTipoAntecedente = t.IdTipoAntecedente);';
UPDATE Catalogo.TipoAntecedente SET Estado = 'Inactivo' WHERE GrupoCOIP IS NULL;

INSERT Catalogo.TipoAntecedente (Nombre, GrupoCOIP, Categoria, PuedeImpedirVinculacion, Estado)
SELECT c.Nombre, c.GrupoCOIP, c.Categoria, 0, 'Activo'
FROM @Catalogo AS c
WHERE NOT EXISTS (SELECT 1 FROM Catalogo.TipoAntecedente AS t WHERE t.Nombre = c.Nombre)
ORDER BY c.Orden;

IF (SELECT COUNT(*) FROM Catalogo.TipoAntecedente WHERE GrupoCOIP IS NOT NULL) <> (SELECT COUNT(*) FROM @Catalogo)
    THROW 57531, 'No se cargaron todos los tipos de antecedente del COIP.', 1;

COMMIT TRANSACTION;
GO
