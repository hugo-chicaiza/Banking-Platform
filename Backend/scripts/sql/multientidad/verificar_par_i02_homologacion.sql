-- Diagnóstico de solo lectura. Destino: CooperativaDB.
SET NOCOUNT ON;

SELECT DB_NAME() AS BaseDestino, t.name AS Tabla,
       CONVERT(nvarchar(40), grupo.value) AS Grupo,
       TYPE_NAME(c.system_type_id) AS TipoIdEntidad, c.is_nullable AS IdEntidadAnulable,
       p.name AS Politica, p.is_enabled AS Activa,
       d.predicate_type_desc AS Predicado, d.operation_desc AS Operacion
FROM sys.tables t
JOIN sys.columns c ON c.object_id=t.object_id AND c.name=N'IdEntidad'
LEFT JOIN sys.extended_properties grupo ON grupo.major_id=t.object_id
    AND grupo.class=1 AND grupo.minor_id=0 AND grupo.name=N'multientidad'
LEFT JOIN sys.security_predicates d ON d.target_object_id=t.object_id
LEFT JOIN sys.security_policies p ON p.object_id=d.object_id
WHERE t.object_id=OBJECT_ID(N'Catalogo.HomologacionCiiu',N'U')
ORDER BY d.predicate_type_desc;
