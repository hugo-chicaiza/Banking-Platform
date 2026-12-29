-- Verificador de solo lectura de la migración 202612281800 en CooperativaDB. La segunda
-- consulta sirve también antes de aplicarla: muestra las dos restricciones de Feriado
-- que cambia.
SET NOCOUNT ON;
DECLARE @esperadas TABLE (Esquema sysname NOT NULL, Tabla sysname NOT NULL PRIMARY KEY);
INSERT @esperadas VALUES
    (N'Contabilidad', N'Feriado'), (N'Parametros', N'SerieIndice'),
    (N'Parametros', N'SerieIndiceValor'), (N'ProductosFinancieros', N'SubProductoCalendario');

SELECT DB_NAME() AS BaseDestino, e.Esquema, e.Tabla,
       CONVERT(nvarchar(40), propiedad.value) AS Grupo,
       TYPE_NAME(columna.system_type_id) AS TipoIdEntidad,
       columna.is_nullable AS IdEntidadAnulable,
       defecto.definition AS IdEntidadDesde,
       predicados.Filtros, predicados.Bloqueos
FROM @esperadas AS e
LEFT JOIN sys.tables AS tabla ON tabla.object_id=OBJECT_ID(e.Esquema + N'.' + e.Tabla)
LEFT JOIN sys.extended_properties AS propiedad
    ON propiedad.class=1 AND propiedad.major_id=tabla.object_id AND propiedad.minor_id=0
    AND propiedad.name=N'multientidad'
LEFT JOIN sys.columns AS columna ON columna.object_id=tabla.object_id AND columna.name=N'IdEntidad'
LEFT JOIN sys.default_constraints AS defecto ON defecto.object_id=columna.default_object_id
OUTER APPLY (
    SELECT COUNT(CASE WHEN p.predicate_type_desc='FILTER' THEN 1 END) AS Filtros,
           COUNT(CASE WHEN p.predicate_type_desc='BLOCK' THEN 1 END) AS Bloqueos
    FROM sys.security_predicates AS p
    JOIN sys.security_policies AS politica ON politica.object_id=p.object_id
    WHERE p.target_object_id=tabla.object_id AND politica.is_enabled=1 AND p.operation IS NULL
      AND politica.object_id=OBJECT_ID(N'Aislamiento.Entidad_' + e.Esquema)
) AS predicados
ORDER BY e.Esquema, e.Tabla;

SELECT N'CK_Feriado_Ambito' AS Restriccion,
       CASE WHEN is_disabled=0 AND is_not_trusted=0 THEN 1 ELSE 0 END AS Vigente,
       CONVERT(nvarchar(max), definition) AS Definicion
FROM sys.check_constraints
WHERE parent_object_id=OBJECT_ID(N'Contabilidad.Feriado') AND name=N'CK_Feriado_Ambito'
UNION ALL
SELECT i.name, CASE WHEN i.is_unique=1 AND i.is_disabled=0 AND i.has_filter=0 THEN 1 ELSE 0 END,
       (SELECT STRING_AGG(CONVERT(nvarchar(max), c.name), N', ') WITHIN GROUP (ORDER BY ic.key_ordinal)
        FROM sys.index_columns AS ic
        JOIN sys.columns AS c ON c.object_id=ic.object_id AND c.column_id=ic.column_id
        WHERE ic.object_id=i.object_id AND ic.index_id=i.index_id AND ic.is_included_column=0)
FROM sys.indexes AS i
WHERE i.object_id=OBJECT_ID(N'Contabilidad.Feriado') AND i.name=N'UQ_Feriado_Nombre_Desde';
