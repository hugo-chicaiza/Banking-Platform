/* CooperativaDB institucional. Solo metadatos, sin datos de operaciones. */
SET NOCOUNT ON;

SELECT SCHEMA_NAME(t.schema_id) AS Esquema, t.name AS Tabla, i.name AS Indice,
       i.is_unique, i.is_disabled, i.is_primary_key, i.is_unique_constraint,
       i.type_desc, i.has_filter, i.filter_definition, kc.name AS Restriccion,
       ic.key_ordinal, c.name AS Columna, ic.is_descending_key
FROM sys.tables AS t
JOIN sys.indexes AS i ON i.object_id = t.object_id
JOIN sys.index_columns AS ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
JOIN sys.columns AS c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
LEFT JOIN sys.key_constraints AS kc
    ON kc.parent_object_id = i.object_id AND kc.unique_index_id = i.index_id
WHERE t.object_id IN (OBJECT_ID(N'Caja.JornadasCaja'), OBJECT_ID(N'Transacciones.Transaccion'))
  AND i.is_unique = 1 AND ic.key_ordinal > 0
ORDER BY Esquema, Tabla, Indice, ic.key_ordinal;

SELECT OBJECT_SCHEMA_NAME(c.object_id) AS Esquema,
       OBJECT_NAME(c.object_id) AS Tabla, c.name AS Columna,
       ty.name AS Tipo, c.max_length, c.precision, c.scale,
       c.is_nullable, c.collation_name, dc.name AS DefaultNombre,
       dc.definition AS DefaultDefinicion, cp.definition AS ExpresionCalculada
FROM sys.columns AS c
JOIN sys.types AS ty ON ty.user_type_id = c.user_type_id
LEFT JOIN sys.default_constraints AS dc ON dc.object_id = c.default_object_id
LEFT JOIN sys.computed_columns AS cp
    ON cp.object_id = c.object_id AND cp.column_id = c.column_id
WHERE c.object_id IN (OBJECT_ID(N'Cuentas.MovimientoTransaccion'),
                      OBJECT_ID(N'Transacciones.Transaccion'),
                      OBJECT_ID(N'ATM.Gaveta'))
   OR (c.object_id = OBJECT_ID(N'Cuentas.Cuenta')
       AND c.name IN (N'Saldo', N'SaldoRetenido', N'FechaUltimoMovimiento'))
ORDER BY Esquema, Tabla, c.column_id;

SELECT fk.name, COL_NAME(fc.parent_object_id, fc.parent_column_id) AS Columna,
       OBJECT_SCHEMA_NAME(fc.referenced_object_id) AS EsquemaDestino,
       OBJECT_NAME(fc.referenced_object_id) AS TablaDestino,
       COL_NAME(fc.referenced_object_id, fc.referenced_column_id) AS ColumnaDestino,
       fc.constraint_column_id, fk.is_disabled, fk.is_not_trusted,
       fk.update_referential_action_desc, fk.delete_referential_action_desc
FROM sys.foreign_keys AS fk
JOIN sys.foreign_key_columns AS fc ON fc.constraint_object_id = fk.object_id
WHERE fk.parent_object_id IN (OBJECT_ID(N'Cuentas.MovimientoTransaccion'),
                              OBJECT_ID(N'ATM.Gaveta'))
ORDER BY fk.name, fc.constraint_column_id;

SELECT name, definition, is_disabled, is_not_trusted
FROM sys.check_constraints
WHERE parent_object_id = OBJECT_ID(N'Cuentas.MovimientoTransaccion');
