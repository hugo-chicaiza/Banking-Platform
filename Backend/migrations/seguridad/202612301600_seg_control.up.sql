-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58070, N'Confirme SeguridadDB como destino de SEG-I03.', 1;
IF COL_LENGTH(N'Seguridad.AccesoFuncionRol', N'IdEntidad') IS NULL
   OR COL_LENGTH(N'Seguridad.PestanaRol', N'IdEntidad') IS NULL
   OR NOT EXISTS (
       SELECT 1 FROM sys.security_policies
       WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Seguridad') AND is_enabled = 1
   )
    THROW 58071, N'Complete el aislamiento multientidad de SeguridadDB antes de SEG-I03.', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF OBJECT_ID('Seguridad.RevisionCritica') IS NULL
 BEGIN
 CREATE TABLE Seguridad.RevisionCritica(
 IdEntidad smallint NOT NULL CONSTRAINT DF_RevisionCritica_IdEntidad
     DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')))
     REFERENCES Organizacion.Entidad(IdEntidad),
 Id bigint IDENTITY, Proponente int NOT NULL, Datos nvarchar(max) NOT NULL,
 Jefes varchar(max) NOT NULL, Afectados varchar(max) NOT NULL, Firmas varchar(max) NOT NULL DEFAULT '[]',
 Seguridad int NULL, Estado varchar(16) NOT NULL DEFAULT 'Pendiente', Creada datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
 PRIMARY KEY (IdEntidad,Id));
 EXEC sys.sp_addextendedproperty @name=N'multientidad',@value=N'Propia',@level0type=N'SCHEMA',@level0name=N'Seguridad',@level1type=N'TABLE',@level1name=N'RevisionCritica';
 EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
 ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.RevisionCritica,
 ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.RevisionCritica;');
 END;
IF OBJECT_ID('Seguridad.EntregaSiem') IS NULL
 BEGIN
 CREATE TABLE Seguridad.EntregaSiem(
 IdEntidad smallint NOT NULL CONSTRAINT DF_EntregaSiem_IdEntidad
     DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')))
     REFERENCES Organizacion.Entidad(IdEntidad),
 Evento bigint NOT NULL, Intentos int NOT NULL DEFAULT 0, EnviadoUTC datetime2 NULL,
 PRIMARY KEY(IdEntidad,Evento));
 EXEC sys.sp_addextendedproperty @name=N'multientidad',@value=N'Propia',@level0type=N'SCHEMA',@level0name=N'Seguridad',@level1type=N'TABLE',@level1name=N'EntregaSiem';
 EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
 ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.EntregaSiem,
 ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.EntregaSiem;');
 END;
IF OBJECT_ID('Auditoria.TipoEvento') IS NOT NULL
BEGIN
 INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
 SELECT v.codigo,v.modulo,'Sensible',0 FROM (VALUES ('TAR_CONSULTADO','tarjetas'),('TRX_CONSULTADO','transacciones'),('CLI_CONSULTADO','clientes')) v(codigo,modulo)
 WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK,HOLDLOCK) WHERE CodigoEvento=v.codigo);
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
 THROW;
END CATCH;
