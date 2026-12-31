SET NOCOUNT ON;
IF DB_NAME()<>N'CooperativaDB'
    THROW 57973, N'Seleccione CooperativaDB para verificar.', 1;

DECLARE @tabla int=OBJECT_ID(N'Organizacion.LimiteSegmento',N'U');
DECLARE @grupo nvarchar(20);
SELECT @grupo=CONVERT(nvarchar(20),value)
FROM sys.extended_properties
WHERE class=1 AND major_id=@tabla AND minor_id=0 AND name=N'multientidad';

IF @grupo IS NULL OR @grupo COLLATE Latin1_General_100_BIN2 <> (N'Com'+NCHAR(250)+N'n')
    OR COL_LENGTH(N'Organizacion.LimiteSegmento',N'IdEntidad') IS NOT NULL
    OR EXISTS (SELECT 1 FROM sys.security_predicates WHERE target_object_id=@tabla)
    THROW 57973, N'LimiteSegmento no tiene la clasificacion comun esperada.', 1;

SELECT DB_NAME() AS BaseDatos,N'Organizacion.LimiteSegmento' AS Catalogo,
       @grupo AS Grupo, COUNT_BIG(*) AS Filas
FROM Organizacion.LimiteSegmento;
