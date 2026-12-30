-- #1068. Solo lectura. Repetir por base y entidad con el contexto RLS autorizado.
-- No enviar datos de titulares ni definiciones que contengan secretos.
DECLARE @e int=TRY_CONVERT(int,SESSION_CONTEXT(N'IdEntidad')),
 @hoy date=CONVERT(date,DATEADD(hour,-5,SYSUTCDATETIME()));
SELECT DB_NAME() AS BaseActual, @e AS IdEntidad, SYSUTCDATETIME() AS LecturaUTC,
 HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','VIEW DEFINITION') AS Visibilidad;
IF DB_NAME() NOT IN (N'SeguridadDB',N'CooperativaDB')
 THROW 50001,'Revise la base de datos.',1;
SELECT o.object_id,SCHEMA_NAME(o.schema_id) AS Esquema,o.name,o.type_desc,o.modify_date,
 c.name AS Columna,TYPE_NAME(c.user_type_id) AS Tipo,c.max_length,c.scale,c.is_nullable,
 c.is_identity,c.is_masked,c.is_computed
FROM sys.objects o LEFT JOIN sys.columns c ON o.object_id=c.object_id
WHERE o.is_ms_shipped=0 ORDER BY o.object_id,c.column_id;
SELECT o.object_id,o.type_desc,p.parameter_id,p.name,TYPE_NAME(p.user_type_id) AS Tipo,
 p.max_length,p.is_output,DATALENGTH(m.definition) AS BytesDefinicion
FROM sys.objects o LEFT JOIN sys.parameters p ON o.object_id=p.object_id
LEFT JOIN sys.sql_modules m ON o.object_id=m.object_id
WHERE o.type IN ('P','PC','FN','IF','TF','TR','V') AND o.is_ms_shipped=0;
SELECT referencing_id,referenced_id,referenced_schema_name,referenced_entity_name
FROM sys.sql_expression_dependencies;
SELECT class_desc,major_id,minor_id,permission_name,state_desc,grantee_principal_id
FROM sys.database_permissions;
SELECT role_principal_id,member_principal_id FROM sys.database_role_members;
SELECT i.object_id,i.index_id,i.name,i.type_desc,i.is_unique,i.is_primary_key,
 i.is_unique_constraint,i.is_disabled,i.has_filter,c.column_id,c.key_ordinal,c.is_included_column
FROM sys.indexes i LEFT JOIN sys.index_columns c ON c.object_id=i.object_id AND c.index_id=i.index_id
WHERE i.object_id IN (SELECT object_id FROM sys.tables WHERE is_ms_shipped=0);
SELECT object_id,parent_object_id,parent_column_id,is_disabled,is_not_trusted FROM sys.check_constraints;
SELECT object_id,parent_object_id,parent_column_id FROM sys.default_constraints;
SELECT f.object_id,f.parent_object_id,f.referenced_object_id,f.is_disabled,f.is_not_trusted,
 c.parent_column_id,c.referenced_column_id FROM sys.foreign_keys f
 JOIN sys.foreign_key_columns c ON c.constraint_object_id=f.object_id;
SELECT object_id,parent_object_id,unique_index_id,type_desc FROM sys.key_constraints;
SELECT p.name,p.is_enabled,r.target_object_id,r.predicate_type_desc,r.operation_desc,r.predicate_definition
FROM sys.security_policies p LEFT JOIN sys.security_predicates r ON r.object_id=p.object_id;
SELECT major_id,CONVERT(nvarchar(80),value) AS Clasificacion FROM sys.extended_properties
WHERE class=1 AND minor_id=0 AND name=N'multientidad';
SELECT t.object_id,t.parent_id,t.is_disabled,e.type_desc FROM sys.triggers t
 LEFT JOIN sys.trigger_events e ON e.object_id=t.object_id;
IF DB_NAME()=N'SeguridadDB'
BEGIN
 SELECT v.Tabla,v.Columna,v.Tipo,v.Bytes,TYPE_NAME(c.user_type_id) AS TipoActual,
 c.max_length,c.is_nullable, CASE WHEN c.column_id IS NULL THEN 'AUSENTE_O_NO_VISIBLE'
 WHEN TYPE_NAME(c.user_type_id)=v.Tipo AND c.max_length=v.Bytes AND c.is_nullable=1
 AND c.is_computed=0 THEN 'OK' ELSE 'REVISAR' END AS Resultado
 FROM (VALUES ('Organizacion.Usuarios','SolicitudMfa','bigint',8),
 ('Organizacion.Usuarios','ControlesMfa','nvarchar',1000),
 ('Organizacion.Usuarios','ExcepcionMfaDesdeUTC','datetime2',8),
 ('Organizacion.Usuarios','ExcepcionMfaHasta','datetime2',8),
 ('Seguridad.SesionPersonal','SolicitudMfa','bigint',8)) v(Tabla,Columna,Tipo,Bytes)
 LEFT JOIN sys.columns c ON c.object_id=OBJECT_ID(v.Tabla) AND c.name=v.Columna;
 SELECT Tabla,OBJECT_ID(Tabla) AS Objeto,HAS_PERMS_BY_NAME(Tabla,'OBJECT','SELECT') AS Lectura,
 HAS_PERMS_BY_NAME(Tabla,'OBJECT','UPDATE') AS Actualizacion,
 HAS_PERMS_BY_NAME(Tabla,'OBJECT','INSERT') AS Insercion
 FROM (VALUES ('Seguridad.SolicitudAprobacion'),('Seguridad.AprobacionAplicada'),
 ('Seguridad.SesionPersonal'),('Seguridad.TransaccionesInterfaz'),('Organizacion.Usuarios'),
 ('Auditoria.Auditoria')) v(Tabla);
 SELECT CodigoEvento,Modulo,Severidad,EnTransaccion FROM Auditoria.TipoEvento;
 IF ISNULL(@e,0)>0
 BEGIN
 SELECT CodigoTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion,EsSensible,Estado
 FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='SEG-MFA-EXCEPCION';
 SELECT a.IdEntidad,a.Estado,COUNT_BIG(*) AS Solicitudes,COUNT_BIG(p.IdSolicitud) AS Aplicadas
 FROM Seguridad.SolicitudAprobacion a LEFT JOIN Seguridad.AprobacionAplicada p
 ON p.IdEntidad=a.IdEntidad AND p.IdSolicitud=a.IdSolicitud AND p.IdOrganizacion=a.IdOrganizacion
 AND p.CodigoTransaccion=a.CodigoTransaccion AND p.HashContenido=a.HashContenido
 WHERE a.IdEntidad=@e AND a.CodigoTransaccion='SEG-MFA-EXCEPCION' GROUP BY a.IdEntidad,a.Estado;
 END;
END;
IF DB_NAME()=N'CooperativaDB' AND ISNULL(@e,0)>0
BEGIN
 -- OPENJSON distingue ausencia, null (0), objeto (5) y lista (4).
 -- Varias filas por valor indican claves repetidas. Revisar antes de proponer.
 SELECT @e AS IdEntidad,p.Clave,p.TipoDato,p.EsSensible,p.AdmiteAgencia,p.Estado,v.VigenciaDesde,
 v.VigenciaHasta,ISJSON(v.Valor) AS JsonValido,
 JSON_VALUE(CASE WHEN ISJSON(v.Valor)=1 THEN v.Valor END,'$.activa') AS Activa,
 DATALENGTH(v.Valor) AS BytesActuales, pol.[type] AS TipoPolitica,
 exc.[type] AS TipoExcepcion, futuras.Total AS IniciosFuturos
 FROM Parametros.Parametro p LEFT JOIN Parametros.ParametroValor v ON p.IdParametro=v.IdParametro
 AND v.IdEntidad=@e AND v.IdAgencia IS NULL AND v.Estado='A' AND v.VigenciaDesde<=@hoy
 AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta>=@hoy)
 OUTER APPLY (SELECT [type],[value] FROM OPENJSON(
   CASE WHEN ISJSON(v.Valor)=1 THEN v.Valor ELSE N'{}' END) WHERE [key]=N'politica') pol
 OUTER APPLY (SELECT [type] FROM OPENJSON(
   CASE WHEN pol.[type]=5 THEN pol.[value] ELSE N'{}' END) WHERE [key]=N'excepcion_authkit') exc
 CROSS APPLY (SELECT COUNT_BIG(*) AS Total FROM Parametros.ParametroValor f
   WHERE f.IdParametro=p.IdParametro AND f.IdEntidad=@e AND f.IdAgencia IS NULL
   AND f.Estado='A' AND f.VigenciaDesde>@hoy) futuras
 WHERE p.Clave='SEG_POLITICA_ROLES';
END;
IF ISNULL(@e,0)<=0 SELECT 'FALTA_CONTEXTO_DE_ENTIDAD' AS Diagnostico;
