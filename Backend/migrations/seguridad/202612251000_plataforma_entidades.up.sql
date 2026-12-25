/* Administracion de entidades: datos que se registran desde la plataforma y concesion de
   administrador de plataforma. La concesion inicial NO va aqui
   (scripts/sql/multientidad/conceder_administrador_plataforma.sql). Referencia es el
   external_id de la organizacion en WorkOS: distinto en cada base, aunque compartan entorno.
   Sin clave foranea a Usuarios: la fase 3 rehace esa clave. Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET LOCK_TIMEOUT 10000;
GO

IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino (scripts/sql/multientidad/confirmar_base.sql).', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF OBJECT_ID(N'Organizacion.Entidad', N'U') IS NULL
    THROW 57950, N'Falta la tabla Organizacion.Entidad.', 1;

IF COL_LENGTH(N'Organizacion.Entidad', N'Nombre') IS NULL
    ALTER TABLE Organizacion.Entidad ADD Nombre nvarchar(250) NULL;
IF COL_LENGTH(N'Organizacion.Entidad', N'RUC') IS NULL
    ALTER TABLE Organizacion.Entidad ADD RUC varchar(13) NULL;
IF COL_LENGTH(N'Organizacion.Entidad', N'Referencia') IS NULL
    ALTER TABLE Organizacion.Entidad ADD Referencia uniqueidentifier NOT NULL
        CONSTRAINT DF_Entidad_Referencia DEFAULT (NEWID());

EXEC sys.sp_executesql N'
IF INDEXPROPERTY(OBJECT_ID(N''Organizacion.Entidad''), N''UX_Entidad_RUC'', ''IndexID'') IS NULL
    CREATE UNIQUE INDEX UX_Entidad_RUC ON Organizacion.Entidad (RUC) WHERE RUC IS NOT NULL;';

IF OBJECT_ID(N'Seguridad.AdministradorPlataforma', N'U') IS NULL
    CREATE TABLE Seguridad.AdministradorPlataforma (
        UsuarioID int NOT NULL CONSTRAINT PK_AdministradorPlataforma PRIMARY KEY CLUSTERED,
        AsignadoPor nvarchar(128) NOT NULL
            CONSTRAINT DF_AdministradorPlataforma_Por DEFAULT (ORIGINAL_LOGIN()),
        FechaAsignacion datetime2(0) NOT NULL
            CONSTRAINT DF_AdministradorPlataforma_Fecha DEFAULT (SYSUTCDATETIME())
    );

IF NOT EXISTS (SELECT 1 FROM sys.extended_properties WHERE class = 1 AND minor_id = 0
               AND name = N'multientidad' AND major_id = OBJECT_ID(N'Seguridad.AdministradorPlataforma'))
BEGIN
    DECLARE @grupo nvarchar(40) = N'Com' + NCHAR(250) + N'n';
    EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = @grupo,
        @level0type = N'SCHEMA', @level0name = N'Seguridad',
        @level1type = N'TABLE', @level1name = N'AdministradorPlataforma';
END;

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES ('PLATAFORMA_ENTIDAD_REGISTRADA', 'seguridad', 'Sensible', 1),
             ('PLATAFORMA_ENTIDAD_EDITADA', 'seguridad', 'Sensible', 1),
             ('PLATAFORMA_ORGANIZACION_CREADA', 'seguridad', 'Sensible', 1),
             ('PLATAFORMA_ADMIN_CONCEDIDO', 'seguridad', 'Seguridad', 1),
             ('PLATAFORMA_ADMIN_RETIRADO', 'seguridad', 'Seguridad', 1))
    AS e(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
                  WHERE CodigoEvento = e.CodigoEvento);
UPDATE Auditoria.TipoEvento SET Estado = 'A'
WHERE CodigoEvento LIKE 'PLATAFORMA[_]%' AND Estado <> 'A';

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
