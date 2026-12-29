SET NOCOUNT ON;
IF DB_NAME()<>N'CooperativaDB'
    THROW 57976, N'Seleccione CooperativaDB para verificar.', 1;
IF (SELECT COUNT(*) FROM sys.columns
    WHERE object_id=OBJECT_ID(N'Catalogo.TipoAntecedente',N'U')
      AND name IN (N'VigenciaDesde',N'VigenciaHasta')
      AND system_type_id=TYPE_ID(N'date') AND is_nullable=1) <> 2
    THROW 57976, N'Faltan columnas date anulables de TipoAntecedente.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.check_constraints
    WHERE parent_object_id=OBJECT_ID(N'Catalogo.TipoAntecedente',N'U')
      AND name=N'CK_TipoAntecedente_Vigencia' AND is_not_trusted=0 AND is_disabled=0)
    THROW 57976, N'Falta la restricción comprobada de vigencia de antecedentes.', 1;
SELECT DB_NAME() AS BaseDatos, name AS Restriccion, is_disabled AS Deshabilitada,
       is_not_trusted AS SinValidar
FROM sys.check_constraints WHERE object_id=OBJECT_ID(N'Catalogo.CK_TipoAntecedente_Vigencia',N'C');
