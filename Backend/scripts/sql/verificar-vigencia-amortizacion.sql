/* Solo lectura. Seleccione CooperativaDB en SSMS. */
IF DB_NAME()<>N'CooperativaDB'
    THROW 57971, N'Seleccione CooperativaDB en SSMS.', 1;
DECLARE @tabla int=OBJECT_ID(N'Catalogo.SistemaAmortizacion', N'U');
SELECT name AS Columna, TYPE_NAME(user_type_id) AS Tipo, is_nullable AS PermiteNulo
FROM sys.columns WHERE object_id=@tabla AND name IN ('VigenciaDesde','VigenciaHasta');
SELECT name AS Restriccion, is_disabled AS Inactiva, is_not_trusted AS SinValidar
FROM sys.check_constraints WHERE parent_object_id=@tabla AND name='CK_SistemaAmortizacion_Vigencia';
IF (SELECT COUNT(*) FROM sys.columns WHERE object_id=@tabla
    AND name IN ('VigenciaDesde','VigenciaHasta') AND TYPE_NAME(user_type_id)='date' AND is_nullable=1)<>2
    OR NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE parent_object_id=@tabla
        AND name='CK_SistemaAmortizacion_Vigencia' AND is_disabled=0 AND is_not_trusted=0)
    THROW 57971, N'Las vigencias del catálogo no están completas.', 1;
