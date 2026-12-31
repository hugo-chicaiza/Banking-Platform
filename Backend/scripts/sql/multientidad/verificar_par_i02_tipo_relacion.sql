IF DB_NAME()<>N'CooperativaDB'
    THROW 57980, N'Seleccione CooperativaDB antes de verificar.', 1;

DECLARE @tabla int=OBJECT_ID(N'Catalogo.TipoRelacionCliente',N'U');
IF NOT EXISTS (
    SELECT 1 FROM sys.extended_properties
    WHERE class=1 AND minor_id=0 AND major_id=@tabla
      AND name=N'multientidad' AND CONVERT(nvarchar(30),value)=N'Común'
) OR (
    SELECT COUNT(*) FROM sys.columns
    WHERE object_id=@tabla AND name IN (N'VigenciaDesde',N'VigenciaHasta')
      AND TYPE_NAME(user_type_id)=N'date' AND is_nullable=1
)<>2 OR NOT EXISTS (
    SELECT 1 FROM sys.check_constraints
    WHERE parent_object_id=@tabla AND name=N'CK_TipoRelacionCliente_Vigencia'
      AND is_disabled=0 AND is_not_trusted=0
)
    THROW 57980, N'Faltan columnas, la clasificación o la restricción de vigencias.', 1;

SELECT DB_NAME() AS BaseDestino, N'Catalogo.TipoRelacionCliente' AS Catalogo,
       c.name AS Columna, TYPE_NAME(c.user_type_id) AS Tipo,
       c.is_nullable AS PermiteNulos, ck.name AS Restriccion
FROM sys.columns c
JOIN sys.check_constraints ck ON ck.parent_object_id=c.object_id
WHERE c.object_id=@tabla AND c.name IN (N'VigenciaDesde',N'VigenciaHasta')
  AND ck.name=N'CK_TipoRelacionCliente_Vigencia'
ORDER BY c.name;
