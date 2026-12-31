IF DB_NAME()<>N'CooperativaDB'
    THROW 57979, N'Seleccione CooperativaDB antes de verificar.', 1;

DECLARE @tabla int=OBJECT_ID(N'Catalogo.TipoDocumentoIdentidad',N'U');
IF NOT EXISTS (
    SELECT 1 FROM sys.extended_properties
    WHERE class=1 AND minor_id=0 AND major_id=@tabla
      AND name=N'multientidad' AND CONVERT(nvarchar(30),value)=N'Común'
)
    THROW 57979, N'Falta acreditar el catálogo común de tipos de documento.', 1;

IF (
    SELECT COUNT(*) FROM sys.columns
    WHERE object_id=@tabla AND name IN (N'VigenciaDesde', N'VigenciaHasta')
      AND TYPE_NAME(user_type_id)=N'date' AND is_nullable=1
)<>2 OR NOT EXISTS (
    SELECT 1 FROM sys.check_constraints
    WHERE parent_object_id=@tabla AND name=N'CK_TipoDocumentoIdentidad_Vigencia'
      AND is_disabled=0 AND is_not_trusted=0
)
    THROW 57979, N'Faltan columnas o la restricción de vigencias.', 1;

SELECT DB_NAME() AS BaseDestino, t.name AS Tabla, CONVERT(nvarchar(30), ep.value) AS Multientidad,
       c.name AS Columna, TYPE_NAME(c.user_type_id) AS Tipo, c.is_nullable AS PermiteNulos,
       ck.name AS Restriccion, ck.definition AS Definicion
FROM sys.tables AS t
JOIN sys.columns AS c ON c.object_id=t.object_id
JOIN sys.check_constraints AS ck ON ck.parent_object_id=t.object_id
JOIN sys.extended_properties AS ep ON ep.class=1 AND ep.major_id=t.object_id AND ep.minor_id=0
WHERE t.object_id=@tabla AND c.name IN (N'VigenciaDesde', N'VigenciaHasta')
  AND ck.name=N'CK_TipoDocumentoIdentidad_Vigencia' AND ep.name=N'multientidad'
ORDER BY c.name;
