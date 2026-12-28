-- Diagnóstico de solo lectura para CooperativaDB.
SET NOCOUNT ON;
SELECT DB_NAME() AS BaseDestino, t.name AS Tabla, CONVERT(nvarchar(30), g.value) AS Grupo,
       t.object_id AS Objeto,
       (SELECT COUNT(*) FROM sys.security_predicates p WHERE p.target_object_id=t.object_id) AS PredicadosRLS
FROM sys.tables t
LEFT JOIN sys.extended_properties g ON g.major_id=t.object_id
    AND g.class=1 AND g.minor_id=0 AND g.name=N'multientidad'
WHERE t.object_id IN (OBJECT_ID(N'Catalogo.Canton'), OBJECT_ID(N'Catalogo.Parroquia'),
                      OBJECT_ID(N'Catalogo.ImportacionGeografia'))
ORDER BY t.name;

SELECT name AS Relacion, is_disabled AS Deshabilitada, is_not_trusted AS NoConfiable
FROM sys.foreign_keys
WHERE parent_object_id=OBJECT_ID(N'Catalogo.Parroquia') AND name=N'FK_Parroquia_Canton';
