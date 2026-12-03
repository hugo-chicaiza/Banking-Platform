/* CooperativaDB · solo lectura. Las dos filas deben estar habilitadas, validadas y sin cascada. */
SELECT fk.name, OBJECT_SCHEMA_NAME(fk.parent_object_id) AS EsquemaOrigen,
       OBJECT_NAME(fk.parent_object_id) AS TablaOrigen, origen.name AS ColumnaOrigen,
       OBJECT_SCHEMA_NAME(fk.referenced_object_id) AS EsquemaDestino,
       OBJECT_NAME(fk.referenced_object_id) AS TablaDestino, destino.name AS ColumnaDestino,
       fk.is_disabled, fk.is_not_trusted, fk.delete_referential_action_desc, fk.update_referential_action_desc
FROM sys.foreign_keys AS fk
JOIN sys.foreign_key_columns AS columnas ON columnas.constraint_object_id = fk.object_id
JOIN sys.columns AS origen ON origen.object_id = columnas.parent_object_id
    AND origen.column_id = columnas.parent_column_id
JOIN sys.columns AS destino ON destino.object_id = columnas.referenced_object_id
    AND destino.column_id = columnas.referenced_column_id
WHERE (fk.parent_object_id = OBJECT_ID(N'Contabilidad.AsientoContable') AND origen.name = 'IdTransaccion')
   OR (fk.parent_object_id = OBJECT_ID(N'Transacciones.Comisiones') AND origen.name = 'IdCuentaContableIngreso')
ORDER BY fk.name;
