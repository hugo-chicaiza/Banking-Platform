-- Verificador de solo lectura de la migración 202612281310 en CooperativaDB.
SET NOCOUNT ON;
DECLARE @esperadas TABLE (Tabla sysname NOT NULL PRIMARY KEY);
INSERT @esperadas VALUES
    (N'CampoAdicional'), (N'CampoRol'), (N'CampoValor'), (N'Etiqueta'), (N'Ayuda'), (N'DisenoComprobante');

SELECT DB_NAME() AS BaseDestino, e.Tabla,
       CONVERT(nvarchar(40), propiedad.value) AS Grupo,
       TYPE_NAME(columna.system_type_id) AS TipoIdEntidad,
       columna.is_nullable AS IdEntidadAnulable,
       defecto.definition AS IdEntidadDesde,
       predicados.Filtros, predicados.Bloqueos
FROM @esperadas AS e
LEFT JOIN sys.tables AS tabla ON tabla.object_id=OBJECT_ID(N'Parametros.' + e.Tabla)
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
      AND politica.object_id=OBJECT_ID(N'Aislamiento.Entidad_Parametros')
) AS predicados
ORDER BY e.Tabla;
