/* PAR-I07.3. Metadatos de CooperativaDB, sin consultar comprobantes emitidos. */
SELECT DB_NAME() AS BaseDestino;

SELECT c.name AS Columna, TYPE_NAME(c.user_type_id) AS Tipo, c.max_length AS Bytes,
       c.is_nullable AS Anulable, c.collation_name AS Cotejamiento
FROM sys.columns AS c
WHERE c.object_id = OBJECT_ID(N'Transacciones.ComprobanteImpresion', N'U')
  AND c.name IN (N'IdEntidad', N'CodigoVerificacion', N'HashVerificacion')
ORDER BY c.name;

SELECT name AS Indice, is_unique AS Unico, has_filter AS Filtrado, is_disabled AS Deshabilitado
FROM sys.indexes
WHERE object_id = OBJECT_ID(N'Transacciones.ComprobanteImpresion', N'U')
  AND name = N'UX_ComprobanteImpresion_CodigoVerificacion';

SELECT name AS Restriccion, is_disabled AS Deshabilitada, is_not_trusted AS NoConfiable
FROM sys.check_constraints
WHERE parent_object_id = OBJECT_ID(N'Transacciones.ComprobanteImpresion', N'U')
  AND name = N'CK_ComprobanteImpresion_Verificacion';

SELECT OBJECT_SCHEMA_NAME(p.target_object_id) AS Esquema,
       OBJECT_NAME(p.target_object_id) AS Tabla, s.name AS Politica,
       p.predicate_type_desc AS Predicado, s.is_enabled AS Activa
FROM sys.security_predicates AS p
JOIN sys.security_policies AS s ON s.object_id = p.object_id
WHERE p.target_object_id IN (
    OBJECT_ID(N'Transacciones.ComprobanteImpresion', N'U'),
    OBJECT_ID(N'Parametros.DisenoComprobante', N'U')
)
ORDER BY Esquema, Tabla, Predicado;
