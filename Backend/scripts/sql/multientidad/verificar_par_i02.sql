-- Ejecutar en la CooperativaDB del ambiente autorizado. Solo lectura.
SET NOCOUNT ON;
IF DB_NAME()<>N'CooperativaDB'
    THROW 57973, N'Abra la CooperativaDB que desea verificar.', 1;

WITH Inventario AS (
    SELECT N'Catalogo' AS Esquema, t.Tabla, t.Grupo
    FROM (VALUES
        (N'ActividadEconomica',N'Común'),
        (N'Canton',N'Común'),
        (N'Parroquia',N'Común'),
        (N'ImportacionCiiu',N'Propia'),
        (N'HomologacionCiiu',N'Propia'),
        (N'ImportacionGeografia',N'Propia'),
        (N'DefinicionEntidad',N'Propia'),
        (N'ValorEntidad',N'Propia'),
        (N'EdicionOficial',N'Común'),
        (N'ValorOficial',N'Común'),
        (N'ImportacionOficial',N'Propia')
    ) AS t(Tabla,Grupo)
)
SELECT i.Tabla, i.Grupo AS GrupoEsperado, CONVERT(nvarchar(20),e.value) AS GrupoReal,
       IIF(t.object_id IS NULL,0,1) AS Existe,
       c.is_nullable AS EntidadAdmiteNulo,
       d.definition AS EntidadPorDefecto,
       SUM(CASE WHEN p.is_enabled=1 AND s.predicate_type_desc='FILTER' THEN 1 ELSE 0 END) AS FiltrosActivos,
       SUM(CASE WHEN p.is_enabled=1 AND s.predicate_type_desc='BLOCK' THEN 1 ELSE 0 END) AS BloqueosActivos
FROM Inventario i
LEFT JOIN sys.tables t ON t.name=i.Tabla AND t.schema_id=SCHEMA_ID(i.Esquema)
LEFT JOIN sys.extended_properties e ON e.class=1 AND e.major_id=t.object_id
    AND e.minor_id=0 AND e.name=N'multientidad'
LEFT JOIN sys.columns c ON c.object_id=t.object_id AND c.name=N'IdEntidad'
LEFT JOIN sys.default_constraints d ON d.object_id=c.default_object_id
LEFT JOIN sys.security_predicates s ON s.target_object_id=t.object_id
LEFT JOIN sys.security_policies p ON p.object_id=s.object_id
GROUP BY i.Tabla,i.Grupo,CONVERT(nvarchar(20),e.value),t.object_id,c.is_nullable,d.definition
ORDER BY i.Tabla;

SELECT COL_LENGTH(N'Catalogo.ActividadEconomica', N'VigenciaDesde') AS LongitudVigenciaDesde,
       COL_LENGTH(N'Catalogo.ActividadEconomica', N'VigenciaHasta') AS LongitudVigenciaHasta;
