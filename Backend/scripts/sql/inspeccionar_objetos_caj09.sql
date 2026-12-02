/* Metadatos de CooperativaDB. Ejecutar en una sesión de solo lectura,
   con VIEW DEFINITION sobre los objetos inspeccionados. No carga tablas de negocio. */
SET NOCOUNT ON;

DECLARE @movimientos int = OBJECT_ID(N'Caja.MovimientosCaja', N'U'),
        @tipos int = OBJECT_ID(N'Caja.TipoMovimientoCaja', N'U'),
        @procedimiento int = OBJECT_ID(N'Cuentas.usp_AplicarMovimientoCuenta', N'P');

SELECT objetivo.Nombre, objetivo.IdObjeto, HAS_PERMS_BY_NAME(
    objetivo.Nombre, 'OBJECT', 'VIEW DEFINITION'
) AS PuedeVerDefinicion
FROM (VALUES (N'Caja.MovimientosCaja', @movimientos),
             (N'Caja.TipoMovimientoCaja', @tipos),
             (N'Cuentas.usp_AplicarMovimientoCuenta', @procedimiento))
    AS objetivo(Nombre, IdObjeto);

SELECT SCHEMA_NAME(t.schema_id) AS Esquema, t.name AS Tabla,
       t.temporal_type_desc, t.is_memory_optimized, t.durability_desc,
       OBJECT_SCHEMA_NAME(t.history_table_id) AS EsquemaHistorial,
       OBJECT_NAME(t.history_table_id) AS TablaHistorial
FROM sys.tables AS t
WHERE t.object_id IN (@movimientos, @tipos);

SELECT OBJECT_NAME(c.object_id) AS Tabla, c.column_id, c.name AS Columna,
       SCHEMA_NAME(ty.schema_id) AS EsquemaTipo, ty.name AS Tipo,
       c.max_length AS LongitudBytes, c.precision, c.scale, c.collation_name,
       c.is_nullable, c.is_sparse, c.is_rowguidcol, c.is_hidden,
       c.generated_always_type_desc, c.encryption_type_desc, c.is_identity,
       id.seed_value, id.increment_value, id.is_not_for_replication,
       c.is_computed, cp.definition AS ExpresionCalculada, cp.is_persisted,
       dc.name AS DefaultNombre, dc.definition AS DefaultDefinicion
FROM sys.columns AS c
JOIN sys.types AS ty ON ty.user_type_id = c.user_type_id
LEFT JOIN sys.identity_columns AS id
  ON id.object_id = c.object_id AND id.column_id = c.column_id
LEFT JOIN sys.computed_columns AS cp
  ON cp.object_id = c.object_id AND cp.column_id = c.column_id
LEFT JOIN sys.default_constraints AS dc ON dc.object_id = c.default_object_id
WHERE c.object_id IN (@movimientos, @tipos)
ORDER BY Tabla, c.column_id;

SELECT fk.name, SCHEMA_NAME(p.schema_id) AS EsquemaOrigen, p.name AS TablaOrigen,
       COL_NAME(p.object_id, fc.parent_column_id) AS ColumnaOrigen,
       SCHEMA_NAME(r.schema_id) AS EsquemaDestino, r.name AS TablaDestino,
       COL_NAME(r.object_id, fc.referenced_column_id) AS ColumnaDestino,
       fc.constraint_column_id, fk.update_referential_action_desc,
       fk.delete_referential_action_desc, fk.is_disabled, fk.is_not_trusted,
       fk.is_not_for_replication
FROM sys.foreign_keys AS fk
JOIN sys.foreign_key_columns AS fc ON fc.constraint_object_id = fk.object_id
JOIN sys.tables AS p ON p.object_id = fk.parent_object_id
JOIN sys.tables AS r ON r.object_id = fk.referenced_object_id
WHERE fk.parent_object_id IN (@movimientos, @tipos)
   OR fk.referenced_object_id IN (@movimientos, @tipos)
ORDER BY EsquemaOrigen, TablaOrigen, fk.name, fc.constraint_column_id;

SELECT OBJECT_NAME(parent_object_id) AS Tabla, name, definition,
       COL_NAME(parent_object_id, parent_column_id) AS Columna,
       is_disabled, is_not_trusted, is_not_for_replication
FROM sys.check_constraints
WHERE parent_object_id IN (@movimientos, @tipos);

SELECT OBJECT_NAME(i.object_id) AS Tabla, i.name, i.type_desc, i.is_unique,
       i.is_primary_key, i.is_unique_constraint, i.is_disabled,
       i.ignore_dup_key, i.fill_factor, i.has_filter, i.filter_definition,
       sp.name AS Espacio, c.name AS Columna, ic.key_ordinal,
       ic.is_descending_key, ic.is_included_column, ic.partition_ordinal
FROM sys.indexes AS i
LEFT JOIN sys.index_columns AS ic
  ON ic.object_id = i.object_id AND ic.index_id = i.index_id
LEFT JOIN sys.columns AS c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
LEFT JOIN sys.data_spaces AS sp ON sp.data_space_id = i.data_space_id
WHERE i.object_id IN (@movimientos, @tipos)
ORDER BY Tabla, i.index_id, ic.index_column_id;

SELECT OBJECT_NAME(t.parent_id) AS Tabla, t.name, t.object_id,
       t.is_disabled, t.is_instead_of_trigger, t.is_not_for_replication,
       e.type_desc AS Evento, e.is_first, e.is_last
FROM sys.triggers AS t
LEFT JOIN sys.trigger_events AS e ON e.object_id = t.object_id
WHERE t.parent_id IN (@movimientos, @tipos);

SELECT SCHEMA_NAME(p.schema_id) AS Esquema, p.name, p.type_desc,
       p.is_auto_executed, p.is_execution_replicated
FROM sys.procedures AS p
WHERE p.object_id = @procedimiento;

SELECT p.parameter_id, p.name, SCHEMA_NAME(t.schema_id) AS EsquemaTipo,
       t.name AS Tipo, p.max_length AS LongitudBytes, p.precision, p.scale,
       p.is_output, p.is_readonly, p.has_default_value
FROM sys.parameters AS p
JOIN sys.types AS t ON t.user_type_id = p.user_type_id
WHERE p.object_id = @procedimiento
ORDER BY p.parameter_id;

/* La definición de un módulo puede incluir texto sensible. Retener módulos con
   indicadores típicos y revisar todo el resultado internamente antes de exportarlo. */
SELECT OBJECT_SCHEMA_NAME(m.object_id) AS Esquema,
       OBJECT_NAME(m.object_id) AS Modulo, m.uses_ansi_nulls,
       m.uses_quoted_identifier, m.is_schema_bound, m.execute_as_principal_id,
       CASE WHEN m.definition IS NULL THEN N'NO VISIBLE O CIFRADA'
            WHEN seguro.Retener = 1 THEN N'REVISIÓN INSTITUCIONAL'
            ELSE N'DISPONIBLE' END AS EstadoDefinicion,
       CASE WHEN seguro.Retener = 0 THEN m.definition END AS Definicion
FROM sys.sql_modules AS m
CROSS APPLY (SELECT CASE WHEN EXISTS (
    SELECT 1 FROM (VALUES (N'%password%'), (N'%secret%'), (N'%credential%'),
        (N'%token%'), (N'%contraseña%'), (N'%sharedaccesssignature%'),
        (N'%api[_]key%'), (N'%https://%'), (N'%http://%')) AS pistas(Patron)
    WHERE LOWER(m.definition) LIKE pistas.Patron
) THEN 1 ELSE 0 END AS Retener) AS seguro
WHERE m.object_id = @procedimiento
   OR m.object_id IN (SELECT object_id FROM sys.triggers
                      WHERE parent_id IN (@movimientos, @tipos));

SELECT OBJECT_NAME(d.referencing_id) AS Modulo, d.referenced_database_name,
       d.referenced_schema_name, d.referenced_entity_name, d.is_ambiguous
FROM sys.sql_expression_dependencies AS d
WHERE d.referencing_id = @procedimiento
   OR d.referencing_id IN (SELECT object_id FROM sys.triggers
                         WHERE parent_id IN (@movimientos, @tipos));
