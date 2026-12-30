-- Verificador de solo lectura de las migraciones 202612301300 y 202612301301 en CooperativaDB.
-- Sirve antes y después de aplicarlas. La última consulta cuenta en la entidad de la sesión.
SET NOCOUNT ON;
SELECT i.name AS Indice, i.is_unique AS Unico, i.is_disabled AS Apagado, i.filter_definition AS Filtro,
       (SELECT STRING_AGG(CONVERT(nvarchar(max), c.name), N', ') WITHIN GROUP (ORDER BY ic.key_ordinal)
        FROM sys.index_columns AS ic
        JOIN sys.columns AS c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
        WHERE ic.object_id = i.object_id AND ic.index_id = i.index_id AND ic.is_included_column = 0)
           AS Columnas
FROM sys.indexes AS i
WHERE i.object_id = OBJECT_ID(N'Clientes.ClienteDocumento') AND i.name LIKE N'UX[_]%'
ORDER BY i.name;

SELECT f.name AS Enlace, CASE WHEN f.is_disabled = 0 AND f.is_not_trusted = 0 THEN 1 ELSE 0 END AS Vigente,
       (SELECT STRING_AGG(CONVERT(nvarchar(max), COL_NAME(c.parent_object_id, c.parent_column_id)), N', ')
                   WITHIN GROUP (ORDER BY c.constraint_column_id)
        FROM sys.foreign_key_columns AS c WHERE c.constraint_object_id = f.object_id) AS Columnas
FROM sys.foreign_keys AS f
WHERE f.parent_object_id = OBJECT_ID(N'Credito.Garante')
  AND f.referenced_object_id = OBJECT_ID(N'Clientes.Cliente')
ORDER BY f.name;

SELECT CONVERT(nvarchar(40), propiedad.value) AS Grupo,
       (SELECT COUNT(*) FROM sys.security_predicates AS p
        JOIN sys.security_policies AS s ON s.object_id = p.object_id AND s.is_enabled = 1
        WHERE p.object_id = OBJECT_ID(N'Aislamiento.Entidad_Clientes')
          AND p.target_object_id = tabla.object_id AND p.operation IS NULL) AS Predicados,
       (SELECT COUNT(*) FROM sys.triggers AS t
        WHERE t.parent_id = tabla.object_id AND t.is_disabled = 0) AS Inmutable
FROM sys.tables AS tabla
LEFT JOIN sys.extended_properties AS propiedad
    ON propiedad.class = 1 AND propiedad.major_id = tabla.object_id AND propiedad.minor_id = 0
    AND propiedad.name = N'multientidad'
WHERE tabla.object_id = OBJECT_ID(N'Clientes.PersonaFusion');

SELECT (SELECT COUNT(*) FROM Clientes.Cliente AS c
        WHERE NOT EXISTS (SELECT 1 FROM Clientes.ClienteDocumento AS d
                          WHERE d.IdCliente = c.IdCliente AND d.IdEntidad = c.IdEntidad
                            AND d.Principal = 1)) AS ClientesSinDocumento,
       (SELECT COUNT(*) FROM Credito.Garante WHERE EsExterno = 1) AS Externos,
       (SELECT COUNT(*) FROM Credito.Garante
        WHERE EsExterno = 1 AND IdCliente IS NOT NULL) AS ExternosConFicha;
