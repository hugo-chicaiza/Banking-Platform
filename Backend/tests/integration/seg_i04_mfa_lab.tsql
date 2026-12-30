IF DB_NAME() NOT LIKE 'Lab1068[_]%' THROW 51000,'Solo laboratorio.',1;
EXEC(N'CREATE SCHEMA Organizacion');
EXEC(N'CREATE SCHEMA Seguridad');
CREATE TABLE Organizacion.Usuarios(IdEntidad smallint NOT NULL,UsuarioID int NOT NULL,PRIMARY KEY(IdEntidad,UsuarioID));
CREATE TABLE Seguridad.SesionPersonal(IdEntidad smallint NOT NULL,Huella binary(32) NOT NULL,PRIMARY KEY(IdEntidad,Huella));
CREATE TABLE Seguridad.SolicitudAprobacion(IdEntidad smallint NOT NULL,IdSolicitud bigint NOT NULL,CodigoTransaccion varchar(20) NOT NULL, UNIQUE(IdEntidad,IdSolicitud));
CREATE TABLE Seguridad.AprobacionAplicada(IdEntidad smallint NOT NULL,CodigoTransaccion varchar(20) NOT NULL);
CREATE TABLE Seguridad.TransaccionesInterfaz(CodigoTransaccion varchar(20) PRIMARY KEY,NombreTransaccion nvarchar(100),Modulo varchar(30),
 BaseObjetivo varchar(12),RolesEjecucion nvarchar(300),PermisoAprobacion varchar(100),EsSensible bit,Estado char(1));
INSERT Organizacion.Usuarios VALUES (1,11),(2,22);
INSERT Seguridad.SesionPersonal VALUES (1,0x01),(2,0x02);
INSERT Seguridad.TransaccionesInterfaz VALUES ('PAR-EDITAR',N'Original','Parametros','cooperativa','[]','par:editar',1,'A');
CREATE ROLE Lector;
GRANT SELECT ON Seguridad.TransaccionesInterfaz TO Lector;
EXEC(N'CREATE FUNCTION dbo.filtro(@e smallint) RETURNS TABLE WITH SCHEMABINDING AS RETURN SELECT 1 ok WHERE @e=CONVERT(smallint,SESSION_CONTEXT(N''IdEntidad''))');
GO
CREATE SECURITY POLICY dbo.Entidades
ADD FILTER PREDICATE dbo.filtro(IdEntidad) ON Organizacion.Usuarios,
ADD BLOCK PREDICATE dbo.filtro(IdEntidad) ON Organizacion.Usuarios,
ADD FILTER PREDICATE dbo.filtro(IdEntidad) ON Seguridad.SesionPersonal,
ADD BLOCK PREDICATE dbo.filtro(IdEntidad) ON Seguridad.SesionPersonal,
ADD FILTER PREDICATE dbo.filtro(IdEntidad) ON Seguridad.SolicitudAprobacion,
ADD BLOCK PREDICATE dbo.filtro(IdEntidad) ON Seguridad.SolicitudAprobacion,
ADD FILTER PREDICATE dbo.filtro(IdEntidad) ON Seguridad.AprobacionAplicada,
ADD BLOCK PREDICATE dbo.filtro(IdEntidad) ON Seguridad.AprobacionAplicada;
EXEC sys.sp_set_session_context N'IdEntidad',1;
