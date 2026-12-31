/* BPM-I01: estado del catalogo antes y despues de las migraciones. SOLO LECTURA (SELECT).
   Ejecutar en SSMS conectado a CooperativaDB. */
SET NOCOUNT ON;

-- 1. Clases admitidas. Antes: 8 clases. Despues: tambien escalamientos y aprobadores.
SELECT cc.name AS Restriccion, cc.definition AS Clases, cc.is_not_trusted AS SinVerificar
FROM sys.check_constraints cc
WHERE cc.parent_object_id = OBJECT_ID(N'Credito.Configuracion')
  AND cc.definition LIKE N'%niveles%';

-- 2. Columnas de los votos. Despues: Organo, Ponderacion y Motivos en ambas tablas.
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

-- 7. Tablas implicadas: columnas, tipos y valores por defecto.
SELECT CONCAT(OBJECT_SCHEMA_NAME(c.object_id), N'.', OBJECT_NAME(c.object_id)) AS Tabla, c.column_id AS Orden, c.name AS Columna,
       TYPE_NAME(c.user_type_id) AS Tipo, c.max_length AS Largo, c.is_nullable AS AdmiteNulo, c.collation_name AS Intercalacion,
       dc.definition AS PorDefecto
FROM sys.columns c LEFT JOIN sys.default_constraints dc ON dc.object_id = c.default_object_id
WHERE c.object_id IN (OBJECT_ID(N'Credito.Configuracion'), OBJECT_ID(N'Credito.CreditoAprobacion'),
    OBJECT_ID(N'Credito.CreditoRevisionVoto'), OBJECT_ID(N'Credito.CreditoCondicionesAprobacion'),
    OBJECT_ID(N'Credito.CreditoRevisionSolicitud'), OBJECT_ID(N'Clientes.ClienteRelacion'),
    OBJECT_ID(N'Clientes.RiesgoCliente'), OBJECT_ID(N'Catalogo.TipoRelacionCliente'))
ORDER BY Tabla, c.column_id;

-- 8. Restricciones, claves foraneas e indices de esas tablas.
SELECT CONCAT(OBJECT_SCHEMA_NAME(o.parent_object_id), N'.', OBJECT_NAME(o.parent_object_id)) AS Tabla, o.type_desc COLLATE DATABASE_DEFAULT AS Clase,
       o.name COLLATE DATABASE_DEFAULT AS Nombre,
       COALESCE(cc.definition COLLATE DATABASE_DEFAULT, OBJECT_NAME(fk.referenced_object_id) COLLATE DATABASE_DEFAULT) AS Detalle
FROM sys.objects o
LEFT JOIN sys.check_constraints cc ON cc.object_id = o.object_id
LEFT JOIN sys.foreign_keys fk ON fk.object_id = o.object_id
WHERE o.parent_object_id IN (OBJECT_ID(N'Credito.Configuracion'), OBJECT_ID(N'Credito.CreditoAprobacion'),
    OBJECT_ID(N'Credito.CreditoRevisionVoto'), OBJECT_ID(N'Catalogo.TipoRelacionCliente'), OBJECT_ID(N'Clientes.ClienteRelacion'))
UNION ALL
SELECT CONCAT(OBJECT_SCHEMA_NAME(i.object_id), N'.', OBJECT_NAME(i.object_id)), N'INDEX', i.name COLLATE DATABASE_DEFAULT,
       CONCAT(i.type_desc COLLATE DATABASE_DEFAULT, N' unico=', i.is_unique, N' filtro=', i.filter_definition COLLATE DATABASE_DEFAULT)
FROM sys.indexes i
WHERE i.name IS NOT NULL AND i.object_id IN (OBJECT_ID(N'Credito.Configuracion'), OBJECT_ID(N'Credito.CreditoAprobacion'),
    OBJECT_ID(N'Credito.CreditoRevisionVoto'), OBJECT_ID(N'Catalogo.TipoRelacionCliente'))
ORDER BY Tabla, Clase, Nombre;

-- 9. Procedimientos, funciones, vistas y disparadores que mencionan esas tablas, y sus parametros.
SELECT CONCAT(OBJECT_SCHEMA_NAME(m.object_id), N'.', OBJECT_NAME(m.object_id)) AS Objeto, o.type_desc AS Clase, m.is_schema_bound AS Ligado,
       (SELECT STRING_AGG(CONCAT(p.name COLLATE DATABASE_DEFAULT, N' ', TYPE_NAME(p.user_type_id) COLLATE DATABASE_DEFAULT), N', ') WITHIN GROUP (ORDER BY p.parameter_id)
        FROM sys.parameters p WHERE p.object_id = m.object_id AND p.parameter_id > 0) AS Parametros
FROM sys.sql_modules m JOIN sys.objects o ON o.object_id = m.object_id
WHERE m.definition LIKE N'%Credito%Configuracion%' OR m.definition LIKE N'%CreditoAprobacion%'
   OR m.definition LIKE N'%CreditoRevisionVoto%' OR m.definition LIKE N'%TipoRelacionCliente%'
ORDER BY Objeto;

-- 10. Permisos sobre esas tablas y sus esquemas. No deben cambiar.
SELECT USER_NAME(p.grantee_principal_id) AS Beneficiario, p.class_desc AS Ambito,
       CASE p.class WHEN 3 THEN SCHEMA_NAME(p.major_id) ELSE CONCAT(OBJECT_SCHEMA_NAME(p.major_id), N'.', OBJECT_NAME(p.major_id)) END AS Objeto,
       COL_NAME(p.major_id, NULLIF(p.minor_id, 0)) AS Columna, p.permission_name AS Permiso, p.state_desc AS Estado
FROM sys.database_permissions p
WHERE (p.class = 3 AND SCHEMA_NAME(p.major_id) IN (N'Credito', N'Clientes', N'Catalogo'))
   OR (p.class = 1 AND p.major_id IN (OBJECT_ID(N'Credito.Configuracion'), OBJECT_ID(N'Credito.CreditoAprobacion'),
       OBJECT_ID(N'Credito.CreditoRevisionVoto'), OBJECT_ID(N'Catalogo.TipoRelacionCliente')))
ORDER BY Beneficiario, Objeto, Permiso;

-- 11 y 12. Clasificacion de datos de los votos; servidor, base y version del motor.
SELECT CONCAT(OBJECT_NAME(sc.major_id), N'.', COL_NAME(sc.major_id, sc.minor_id)) AS Columna, CONVERT(nvarchar(128), sc.label) AS Etiqueta,
       CONVERT(nvarchar(128), sc.information_type) AS TipoInformacion
FROM sys.sensitivity_classifications sc
WHERE sc.major_id IN (OBJECT_ID(N'Credito.CreditoAprobacion'), OBJECT_ID(N'Credito.CreditoRevisionVoto'));
SELECT CONVERT(nvarchar(128), @@SERVERNAME) AS Servidor, DB_NAME() AS Base, CONVERT(int, SERVERPROPERTY('EngineEdition')) AS Edicion, d.compatibility_level AS Compatibilidad
FROM sys.databases d WHERE d.database_id = DB_ID();
