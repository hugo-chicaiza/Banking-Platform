/* BPM-I01: estado del catalogo antes y despues de las migraciones. SOLO LECTURA (SELECT).
   Ejecutar en SSMS conectado a CooperativaDB. */
SET NOCOUNT ON;

-- 1. Clases admitidas. Antes: 8 clases. Despues: tambien escalamientos y aprobadores.
SELECT cc.name AS Restriccion, cc.definition AS Clases, cc.is_not_trusted AS SinVerificar
FROM sys.check_constraints cc
WHERE cc.parent_object_id = OBJECT_ID(N'Credito.Configuracion')
  AND cc.definition LIKE N'%niveles%';

-- 2. Columnas de los votos. Despues: Organo y Motivos en ambas tablas.
SELECT OBJECT_NAME(c.object_id) AS Tabla, c.name AS Columna, TYPE_NAME(c.user_type_id) AS Tipo,
       c.max_length AS Largo, c.is_nullable AS AdmiteNulo
FROM sys.columns c
WHERE c.object_id IN (OBJECT_ID(N'Credito.CreditoAprobacion'), OBJECT_ID(N'Credito.CreditoRevisionVoto'))
ORDER BY Tabla, c.column_id;

-- 3. Tipos de vinculo. Despues: SujetoCupo y Vinculado, en estado A.
SELECT Codigo, Nombre, UnaVigente, RequiereSoporte, Estado FROM Catalogo.TipoRelacionCliente ORDER BY Codigo;

-- 4. Clasificacion multientidad y politicas de aislamiento. No debe cambiar.
SELECT CONCAT(OBJECT_SCHEMA_NAME(t.object_id), N'.', t.name) AS Tabla,
       CONVERT(nvarchar(30), ep.value) AS Clasificacion,
       (SELECT COUNT(*) FROM sys.security_predicates p
        JOIN sys.security_policies s ON s.object_id = p.object_id AND s.is_enabled = 1
        WHERE p.target_object_id = t.object_id) AS PredicadosActivos
FROM sys.tables t
LEFT JOIN sys.extended_properties ep
  ON ep.class = 1 AND ep.major_id = t.object_id AND ep.minor_id = 0 AND ep.name = N'multientidad'
WHERE t.object_id IN (OBJECT_ID(N'Credito.Configuracion'), OBJECT_ID(N'Credito.CreditoAprobacion'),
    OBJECT_ID(N'Credito.CreditoRevisionVoto'), OBJECT_ID(N'Catalogo.TipoRelacionCliente'));

-- 5. Disparadores de los votos: el de voto inmutable debe seguir activo.
SELECT OBJECT_NAME(parent_id) AS Tabla, name AS Disparador, is_disabled AS Deshabilitado
FROM sys.triggers
WHERE parent_id IN (OBJECT_ID(N'Credito.CreditoAprobacion'), OBJECT_ID(N'Credito.CreditoRevisionVoto'));

-- 6. Configuracion por entidad (repetir por cada entidad: EXEC sp_set_session_context N'IdEntidad', <id>).
SELECT IdEntidad, Clase, Alcance, VigenciaDesde, VigenciaHasta, PorConfirmar
FROM Credito.Configuracion
WHERE Clase IN ('niveles', 'escalamientos', 'aprobadores')
ORDER BY IdEntidad, Clase, Alcance, VigenciaDesde;
