-- Verificador de solo lectura de la migración 202612292000 en CooperativaDB. La tercera
-- consulta mira la entidad de la sesión: para revisar otra, fije antes su contexto
-- (EXEC sys.sp_set_session_context N'IdEntidad', <id>).
SET NOCOUNT ON;
DECLARE @esperadas TABLE (Esquema sysname NOT NULL, Tabla sysname NOT NULL PRIMARY KEY);
INSERT @esperadas VALUES
    (N'Contabilidad', N'FeriadoNacional'), (N'Parametros', N'SerieOficial'),
    (N'Parametros', N'SerieOficialValor');

-- 1. Tablas comunes: sin IdEntidad ni política
SELECT DB_NAME() AS BaseDestino, e.Esquema, e.Tabla,
       CONVERT(nvarchar(40), propiedad.value) AS Grupo,
       CASE WHEN COL_LENGTH(e.Esquema + N'.' + e.Tabla, N'IdEntidad') IS NULL THEN 0 ELSE 1 END AS TieneIdEntidad,
       (SELECT COUNT(*) FROM sys.security_predicates AS p
        WHERE p.target_object_id=tabla.object_id) AS Predicados
FROM @esperadas AS e
LEFT JOIN sys.tables AS tabla ON tabla.object_id=OBJECT_ID(e.Esquema + N'.' + e.Tabla)
LEFT JOIN sys.extended_properties AS propiedad
    ON propiedad.class=1 AND propiedad.major_id=tabla.object_id AND propiedad.minor_id=0
    AND propiedad.name=N'multientidad'
ORDER BY e.Esquema, e.Tabla;

-- 2. El enlace de Contabilidad.Feriado y su aislamiento
SELECT N'CK_Feriado_Nacional' AS Pieza,
       COUNT(CASE WHEN is_disabled=0 AND is_not_trusted=0 THEN 1 END) AS Vigente
FROM sys.check_constraints
WHERE parent_object_id=OBJECT_ID(N'Contabilidad.Feriado') AND name=N'CK_Feriado_Nacional'
UNION ALL
SELECT N'FK_Feriado_FeriadoNacional', COUNT(CASE WHEN is_disabled=0 AND is_not_trusted=0 THEN 1 END)
FROM sys.foreign_keys
WHERE parent_object_id=OBJECT_ID(N'Contabilidad.Feriado') AND name=N'FK_Feriado_FeriadoNacional'
UNION ALL
SELECT N'UX_Feriado_FeriadoNacional', COUNT(CASE WHEN is_unique=1 AND is_disabled=0 THEN 1 END)
FROM sys.indexes
WHERE object_id=OBJECT_ID(N'Contabilidad.Feriado') AND name=N'UX_Feriado_FeriadoNacional'
UNION ALL
SELECT N'Filtro y bloqueo de Feriado',
       CASE WHEN COUNT(DISTINCT p.predicate_type_desc)=2 THEN 1 ELSE 0 END
FROM sys.security_predicates AS p
JOIN sys.security_policies AS s ON s.object_id=p.object_id AND s.is_enabled=1
WHERE p.target_object_id=OBJECT_ID(N'Contabilidad.Feriado') AND p.operation IS NULL
  AND p.predicate_type_desc IN ('FILTER','BLOCK');

-- 3. Feriados nacionales que la entidad de la sesión no tiene o tiene distintos
SELECT SESSION_CONTEXT(N'IdEntidad') AS Entidad, n.IdFeriadoNacional, n.Nombre, n.FechaDesde,
       CASE WHEN f.IdFeriado IS NULL THEN N'Sin copia' ELSE N'Distinta' END AS Diferencia
FROM Contabilidad.FeriadoNacional AS n
LEFT JOIN Contabilidad.Feriado AS f ON f.IdFeriadoNacional=n.IdFeriadoNacional
WHERE f.IdFeriado IS NULL OR EXISTS (
    SELECT n.Nombre, n.FechaDesde, n.FechaHasta, n.FechaOriginal, n.MotivoTraslado
    EXCEPT
    SELECT f.Nombre, f.FechaDesde, f.FechaHasta, f.FechaOriginal, f.MotivoTraslado)
ORDER BY n.FechaDesde;
