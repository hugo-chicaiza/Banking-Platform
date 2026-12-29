-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57950,'Confirme SeguridadDB.',1;
BEGIN TRANSACTION;

IF COL_LENGTH('Organizacion.Usuarios','BloqueoPersonalHasta') IS NULL
 ALTER TABLE Organizacion.Usuarios ADD
 BloqueoPersonalHasta datetime2 NULL, CortePersonalUTC datetime2 NULL,
 VigenteDesdeUTC datetime2 NULL,VigenteHastaUTC datetime2 NULL,
 SoporteTemporal bit NOT NULL DEFAULT(0), BajaPersonalUTC datetime2 NULL,
 UmbralPersonal tinyint NOT NULL DEFAULT(5) CHECK(UmbralPersonal BETWEEN 1 AND 6),
 MinutosBloqueo smallint NOT NULL DEFAULT(30) CHECK(MinutosBloqueo>=30),
 DiasSinUso tinyint NOT NULL DEFAULT(90) CHECK(DiasSinUso BETWEEN 1 AND 90);
IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID('Organizacion.Usuarios') AND name='UX_Personal_Proveedor')
 CREATE UNIQUE INDEX UX_Personal_Proveedor ON Organizacion.Usuarios(IdEntidad,KeyUsuario) WHERE KeyUsuario IS NOT NULL;

IF OBJECT_ID(N'Seguridad.EventoPersonal',N'U') IS NULL
BEGIN
 CREATE TABLE Seguridad.EventoPersonal(
 IdEntidad smallint NOT NULL CONSTRAINT DF_EventoPersonal_IdEntidad DEFAULT(CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
 Evento varchar(100) NOT NULL,UsuarioID int NOT NULL,Tipo varchar(40) NOT NULL,
 CreadoUTC datetime2 NOT NULL DEFAULT SYSUTCDATETIME(), Avisado bit NOT NULL DEFAULT 0,
 HuellaObjetivo binary(32) NULL, Revocar bit NOT NULL DEFAULT 0, PRIMARY KEY(IdEntidad,Evento));
 EXEC sys.sp_addextendedproperty @name=N'multientidad',@value=N'Propia',
 @level0type=N'SCHEMA',@level0name=N'Seguridad',@level1type=N'TABLE',@level1name=N'EventoPersonal';
END;
IF OBJECT_ID(N'Aislamiento.fn_Filtro') IS NOT NULL AND NOT EXISTS
 (SELECT 1 FROM sys.security_predicates WHERE target_object_id=OBJECT_ID('Seguridad.EventoPersonal'))
 EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
 ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.EventoPersonal,
 ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.EventoPersonal;');


IF OBJECT_ID(N'Seguridad.SesionPersonal',N'U') IS NULL
BEGIN
 CREATE TABLE Seguridad.SesionPersonal(
 IdEntidad smallint NOT NULL CONSTRAINT DF_SesionPersonal_IdEntidad DEFAULT(CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
 Huella binary(32) NOT NULL, UsuarioID int NOT NULL, PRIMARY KEY(IdEntidad,Huella));
 EXEC sys.sp_addextendedproperty @name=N'multientidad',@value=N'Propia',
 @level0type=N'SCHEMA',@level0name=N'Seguridad',@level1type=N'TABLE',@level1name=N'SesionPersonal';
END;
IF OBJECT_ID(N'Aislamiento.fn_Filtro') IS NOT NULL AND NOT EXISTS
 (SELECT 1 FROM sys.security_predicates WHERE target_object_id=OBJECT_ID('Seguridad.SesionPersonal'))
 EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
 ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.SesionPersonal,
 ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.SesionPersonal;');


IF NOT EXISTS(SELECT 1 FROM Sistema.Tarea WHERE Codigo='SEG_INACTIVAR_PERSONAL')
 INSERT Sistema.Tarea(Codigo,Descripcion,Modulo,Programacion,PermiteManual,VentanaEsperadaMin,Estado,HorarioIntervaloSeg)
 VALUES('SEG_INACTIVAR_PERSONAL',N'Inactiva personal y reintenta cierres de sesión','Seguridad','Cada minuto',0,5,'A',60);

IF COL_LENGTH('Organizacion.Usuarios','IngresoPersonalUTC') IS NULL
 ALTER TABLE Organizacion.Usuarios ADD IngresoPersonalUTC datetime2 NULL;
IF COL_LENGTH('Seguridad.EventoPersonal','OrigenUTC') IS NULL
 ALTER TABLE Seguridad.EventoPersonal ADD OrigenUTC datetime2 NULL;
COMMIT;
