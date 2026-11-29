/* Actividades económicas con la clasificación CIIU 4.0 (2026-11-29): 21 secciones (nivel 1)
   y 88 divisiones (nivel 2) con su sección padre. El cliente se registra con una división.

   Las 9 actividades anteriores (sin código) se reemplazan: los clientes que las usaban pasan
   a la división equivalente; una actividad antigua que siga en uso y no tenga equivalencia
   queda inactiva en vez de borrarse. La descripción ya no es única en toda la tabla (la
   sección D y la división 35 se llaman igual): ahora es única dentro de cada padre. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57530, 'Falta confirmar la base destino (actividades CIIU).', 1;
IF OBJECT_ID(N'Catalogo.ActividadEconomica', N'U') IS NULL
    THROW 57530, 'No existe Catalogo.ActividadEconomica.', 1;

-- Columnas nuevas (un lote propio: las consultas de abajo ya las ven)
IF COL_LENGTH(N'Catalogo.ActividadEconomica', N'CodigoCIIU') IS NULL
    ALTER TABLE Catalogo.ActividadEconomica ADD CodigoCIIU varchar(2) NULL;
IF COL_LENGTH(N'Catalogo.ActividadEconomica', N'Nivel') IS NULL
    ALTER TABLE Catalogo.ActividadEconomica ADD Nivel tinyint NULL;
IF COL_LENGTH(N'Catalogo.ActividadEconomica', N'IdActividadPadre') IS NULL
    ALTER TABLE Catalogo.ActividadEconomica ADD IdActividadPadre int NULL;
IF COL_LENGTH(N'Catalogo.ActividadEconomica', N'VersionCIIU') IS NULL
    ALTER TABLE Catalogo.ActividadEconomica ADD VersionCIIU varchar(5) NULL;
GO

SET XACT_ABORT ON;
SET NOCOUNT ON;
IF EXISTS (SELECT 1 FROM Catalogo.ActividadEconomica WHERE Nivel = 2 AND VersionCIIU = '4.0')
    RETURN;  -- ya cargada

BEGIN TRANSACTION;

IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UQ_ActividadEconomica_Descripcion'
           AND object_id = OBJECT_ID(N'Catalogo.ActividadEconomica'))
    ALTER TABLE Catalogo.ActividadEconomica DROP CONSTRAINT UQ_ActividadEconomica_Descripcion;

DECLARE @Secciones TABLE (Codigo varchar(2) PRIMARY KEY, Descripcion varchar(200) NOT NULL);
INSERT @Secciones VALUES
('A', 'Agricultura, ganadería, silvicultura y pesca'),
('B', 'Explotación de minas y canteras'),
('C', 'Industrias manufactureras'),
('D', 'Suministro de electricidad, gas, vapor y aire acondicionado'),
('E', 'Distribución de agua, alcantarillado y gestión de desechos'),
('F', 'Construcción'),
('G', 'Comercio al por mayor y menor; reparación de vehículos'),
('H', 'Transporte y almacenamiento'),
('I', 'Actividades de alojamiento y servicio de comidas'),
('J', 'Información y comunicación'),
('K', 'Actividades financieras y de seguros'),
('L', 'Actividades inmobiliarias'),
('M', 'Actividades profesionales, científicas y técnicas'),
('N', 'Actividades de servicios administrativos y de apoyo'),
('O', 'Administración pública y defensa'),
('P', 'Enseñanza'),
('Q', 'Actividades de atención de la salud humana y asistencia social'),
('R', 'Artes, entretenimiento y recreación'),
('S', 'Otras actividades de servicios'),
('T', 'Actividades de los hogares como empleadores'),
('U', 'Actividades de organizaciones y órganos extraterritoriales');

DECLARE @Divisiones TABLE (Seccion varchar(2) NOT NULL, Codigo varchar(2) PRIMARY KEY, Descripcion varchar(200) NOT NULL);
INSERT @Divisiones VALUES
('A','01','Agricultura, ganadería, caza y actividades de servicios conexas'),
('A','02','Silvicultura y extracción de madera'),
('A','03','Pesca y acuicultura'),
('B','05','Extracción de carbón de piedra y lignito'),
('B','06','Extracción de petróleo crudo y gas natural'),
('B','07','Extracción de minerales metalíferos'),
('B','08','Explotación de otras minas y canteras'),
('B','09','Actividades de servicios de apoyo para la explotación de minas y canteras'),
('C','10','Elaboración de productos alimenticios'),
('C','11','Elaboración de bebidas'),
('C','12','Elaboración de productos de tabaco'),
('C','13','Fabricación de productos textiles'),
('C','14','Fabricación de prendas de vestir'),
('C','15','Fabricación de cueros y productos conexos'),
('C','16','Producción de madera y fabricación de productos de madera'),
('C','17','Fabricación de papel y productos de papel'),
('C','18','Impresión y reproducción de grabaciones'),
('C','19','Fabricación de coque y productos de la refinación del petróleo'),
('C','20','Fabricación de sustancias y productos químicos'),
('C','21','Fabricación de productos farmacéuticos'),
('C','22','Fabricación de productos de caucho y plástico'),
('C','23','Fabricación de otros productos minerales no metálicos'),
('C','24','Fabricación de metales comunes'),
('C','25','Fabricación de productos elaborados de metal'),
('C','26','Fabricación de productos de informática, electrónica y óptica'),
('C','27','Fabricación de equipo eléctrico'),
('C','28','Fabricación de maquinaria y equipo'),
('C','29','Fabricación de vehículos automotores'),
('C','30','Fabricación de otros tipos de equipos de transporte'),
('C','31','Fabricación de muebles'),
('C','32','Otras industrias manufactureras'),
('C','33','Reparación e instalación de maquinaria y equipo'),
('D','35','Suministro de electricidad, gas, vapor y aire acondicionado'),
('E','36','Captación, tratamiento y distribución de agua'),
('E','37','Evacuación de aguas residuales'),
('E','38','Recolección, tratamiento y eliminación de desechos'),
('E','39','Actividades de descontaminación y gestión de desechos'),
('F','41','Construcción de edificios'),
('F','42','Obras de ingeniería civil'),
('F','43','Actividades especializadas de la construcción'),
('G','45','Comercio y reparación de vehículos automotores y motocicletas'),
('G','46','Comercio al por mayor'),
('G','47','Comercio al por menor'),
('H','49','Transporte por vía terrestre y por tuberías'),
('H','50','Transporte por vía acuática'),
('H','51','Transporte por vía aérea'),
('H','52','Almacenamiento y actividades de apoyo al transporte'),
('H','53','Actividades postales y de mensajería'),
('I','55','Actividades de alojamiento'),
('I','56','Servicio de alimento y bebida'),
('J','58','Actividades de publicación'),
('J','59','Producción cinematográfica y audiovisual'),
('J','60','Programación y transmisión'),
('J','61','Telecomunicaciones'),
('J','62','Programación y consultoría informática'),
('J','63','Actividades de servicios de información'),
('K','64','Actividades de servicios financieros'),
('K','65','Seguros, reaseguros y fondos de pensiones'),
('K','66','Actividades auxiliares de servicios financieros'),
('L','68','Actividades inmobiliarias'),
('M','69','Actividades jurídicas y de contabilidad'),
('M','70','Actividades de oficinas principales y consultoría de gestión'),
('M','71','Actividades de arquitectura e ingeniería'),
('M','72','Investigación científica y desarrollo'),
('M','73','Publicidad y estudios de mercado'),
('M','74','Otras actividades profesionales, científicas y técnicas'),
('M','75','Actividades veterinarias'),
('N','77','Actividades de alquiler y arrendamiento'),
('N','78','Actividades de empleo'),
('N','79','Actividades de agencias de viajes y operadores turísticos'),
('N','80','Actividades de seguridad e investigación'),
('N','81','Actividades de servicios a edificios y paisajismo'),
('N','82','Actividades administrativas y de apoyo a empresas'),
('O','84','Administración pública y defensa'),
('P','85','Enseñanza'),
('Q','86','Actividades de atención de la salud humana'),
('Q','87','Actividades de atención en instituciones'),
('Q','88','Actividades de asistencia social sin alojamiento'),
('R','90','Actividades creativas, artísticas y de entretenimiento'),
('R','91','Bibliotecas, archivos, museos y otras actividades culturales'),
('R','92','Actividades de juegos de azar y apuestas'),
('R','93','Actividades deportivas y recreativas'),
('S','94','Actividades de asociaciones'),
('S','95','Reparación de computadores y efectos personales'),
('S','96','Otras actividades de servicios personales'),
('T','97','Actividades de los hogares como empleadores'),
('T','98','Actividades no diferenciadas de los hogares como productores para uso propio'),
('U','99','Actividades de organizaciones y órganos extraterritoriales');

-- AreaActividad guarda el nombre de la sección: es lo que la pantalla de clientes agrupa
INSERT Catalogo.ActividadEconomica (Descripcion, AreaActividad, Estado, FechaRegistro, CodigoCIIU, Nivel, IdActividadPadre, VersionCIIU)
SELECT s.Descripcion, LEFT(s.Descripcion, 100), 'A', SYSDATETIME(), s.Codigo, 1, NULL, '4.0'
FROM @Secciones AS s;

INSERT Catalogo.ActividadEconomica (Descripcion, AreaActividad, Estado, FechaRegistro, CodigoCIIU, Nivel, IdActividadPadre, VersionCIIU)
SELECT d.Descripcion, LEFT(s.Descripcion, 100), 'A', SYSDATETIME(), d.Codigo, 2, p.IdActividadEconomica, '4.0'
FROM @Divisiones AS d
JOIN @Secciones AS s ON s.Codigo = d.Seccion
JOIN Catalogo.ActividadEconomica AS p ON p.CodigoCIIU = d.Seccion AND p.Nivel = 1 AND p.VersionCIIU = '4.0';

-- Los clientes con una actividad antigua pasan a la división CIIU equivalente
DECLARE @Equivalencia TABLE (Descripcion varchar(200) PRIMARY KEY, Division varchar(2) NOT NULL);
INSERT @Equivalencia VALUES
('Enseñanza secundaria', '85'),
('Venta al por menor de alimentos', '47'),
('Servicios de contabilidad y auditoría', '69'),
('Transporte de carga por carretera', '49'),
('Venta al por mayor de materiales de construcción', '46'),
('Administración pública en general', '84'),
('Cultivo de hortalizas', '01'),
('Elaboración de productos de panadería', '10'),
('Actividades de enfermería', '86');

UPDATE c SET IdActividadEconomica = nueva.IdActividadEconomica
FROM Clientes.Cliente AS c
JOIN Catalogo.ActividadEconomica AS vieja ON vieja.IdActividadEconomica = c.IdActividadEconomica AND vieja.Nivel IS NULL
JOIN @Equivalencia AS e ON e.Descripcion = vieja.Descripcion
JOIN Catalogo.ActividadEconomica AS nueva ON nueva.CodigoCIIU = e.Division AND nueva.Nivel = 2 AND nueva.VersionCIIU = '4.0';

-- Antiguas sin uso: se borran; con uso y sin equivalencia: quedan inactivas
DELETE vieja FROM Catalogo.ActividadEconomica AS vieja
WHERE vieja.Nivel IS NULL
  AND NOT EXISTS (SELECT 1 FROM Clientes.Cliente AS c WHERE c.IdActividadEconomica = vieja.IdActividadEconomica);
UPDATE Catalogo.ActividadEconomica SET Estado = 'I' WHERE Nivel IS NULL;

IF (SELECT COUNT(*) FROM Catalogo.ActividadEconomica WHERE Nivel = 1 AND VersionCIIU = '4.0') <> 21
   OR (SELECT COUNT(*) FROM Catalogo.ActividadEconomica WHERE Nivel = 2 AND VersionCIIU = '4.0') <> (SELECT COUNT(*) FROM @Divisiones)
    THROW 57530, 'No se cargaron todas las secciones y divisiones CIIU.', 1;

COMMIT TRANSACTION;
GO

SET XACT_ABORT ON;
-- Reglas del árbol: la sección no tiene padre, la división sí; código único por versión
IF NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = N'FK_ActividadEconomica_Padre')
    ALTER TABLE Catalogo.ActividadEconomica ADD CONSTRAINT FK_ActividadEconomica_Padre
        FOREIGN KEY (IdActividadPadre) REFERENCES Catalogo.ActividadEconomica (IdActividadEconomica);
IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_ActividadEconomica_Nivel')
    ALTER TABLE Catalogo.ActividadEconomica ADD CONSTRAINT CK_ActividadEconomica_Nivel CHECK (
        (Nivel IS NULL AND IdActividadPadre IS NULL)
        OR (Nivel = 1 AND IdActividadPadre IS NULL AND CodigoCIIU IS NOT NULL)
        OR (Nivel = 2 AND IdActividadPadre IS NOT NULL AND CodigoCIIU IS NOT NULL));
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_ActividadEconomica_Codigo_Version'
               AND object_id = OBJECT_ID(N'Catalogo.ActividadEconomica'))
    CREATE UNIQUE INDEX UX_ActividadEconomica_Codigo_Version
        ON Catalogo.ActividadEconomica (CodigoCIIU, VersionCIIU) WHERE CodigoCIIU IS NOT NULL;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_ActividadEconomica_Padre_Descripcion'
               AND object_id = OBJECT_ID(N'Catalogo.ActividadEconomica'))
    CREATE UNIQUE INDEX UX_ActividadEconomica_Padre_Descripcion
        ON Catalogo.ActividadEconomica (IdActividadPadre, Descripcion);
GO
