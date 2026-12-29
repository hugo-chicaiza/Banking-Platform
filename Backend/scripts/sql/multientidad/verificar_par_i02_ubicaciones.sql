SET NOCOUNT ON;
IF DB_NAME()<>N'CooperativaDB'
    THROW 57972, N'Seleccione CooperativaDB para verificar.', 1;
IF (SELECT COUNT(*) FROM sys.columns
    WHERE object_id IN (OBJECT_ID(N'Catalogo.Paises',N'U'),OBJECT_ID(N'Catalogo.Ciudad',N'U'))
      AND name IN (N'VigenciaDesde',N'VigenciaHasta')
      AND system_type_id=TYPE_ID(N'date') AND is_nullable=1) <> 4
    THROW 57972, N'Faltan columnas de vigencia de países o ciudades.', 1;
IF (SELECT COUNT(*) FROM sys.check_constraints
    WHERE (parent_object_id=OBJECT_ID(N'Catalogo.Paises',N'U') AND name=N'CK_Paises_Vigencia'
      OR parent_object_id=OBJECT_ID(N'Catalogo.Ciudad',N'U') AND name=N'CK_Ciudad_Vigencia')
      AND is_not_trusted=0 AND is_disabled=0) <> 2
    THROW 57972, N'Faltan restricciones activas de vigencia de países o ciudades.', 1;

SELECT DB_NAME() AS BaseDatos, OBJECT_NAME(parent_object_id) AS Catalogo,
       name AS Restriccion, is_disabled AS Deshabilitada, is_not_trusted AS SinValidar
FROM sys.check_constraints
WHERE (parent_object_id=OBJECT_ID(N'Catalogo.Paises',N'U') AND name=N'CK_Paises_Vigencia'
   OR parent_object_id=OBJECT_ID(N'Catalogo.Ciudad',N'U') AND name=N'CK_Ciudad_Vigencia');
