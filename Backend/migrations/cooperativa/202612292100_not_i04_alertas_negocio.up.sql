-- multientidad: una-vez
/* NOT-I04.1 y NOT-I04.2 (#848, #849) · Reglas de alertas de negocio por entidad, sus alertas
   y el historial de su atencion, que no se modifica ni se borra. Repetible.
   Las reglas nacen inactivas y sin responsable. Reversion: .down.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Organizacion.Entidad', N'U') IS NULL
   OR NOT EXISTS (SELECT 1 FROM sys.security_policies
                  WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones') AND is_enabled = 1)
    THROW 57953, N'Faltan el registro de entidades o los avisos (NOT-I01).', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF OBJECT_ID(N'Notificaciones.ReglaNegocio', N'U') IS NULL
BEGIN
    CREATE TABLE Notificaciones.ReglaNegocio (
        IdEntidad smallint NOT NULL CONSTRAINT DF_ReglaNegocio_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        Codigo varchar(40) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Umbral decimal(18,2) NOT NULL,
        FrecuenciaMinutos int NOT NULL,
        IdUsuarioResponsable int NULL, -- SeguridadDB: Organizacion.Usuarios
        IdCargoResponsable int NULL,   -- SeguridadDB: Organizacion.Cargo
        Activa bit NOT NULL CONSTRAINT DF_ReglaNegocio_Activa DEFAULT (0),
        UltimaEvaluacionUtc datetime2(3) NULL,
        Version int NOT NULL CONSTRAINT DF_ReglaNegocio_Version DEFAULT (1),
        ModificadoPor varchar(64) NULL,
        FechaModificacionUtc datetime2(3) NULL,
        CONSTRAINT PK_ReglaNegocio PRIMARY KEY (IdEntidad, Codigo),
        CONSTRAINT CK_ReglaNegocio_Frecuencia CHECK (FrecuenciaMinutos BETWEEN 5 AND 10080),
        CONSTRAINT CK_ReglaNegocio_Responsable CHECK (
            (IdUsuarioResponsable IS NULL OR IdCargoResponsable IS NULL)
            AND (Activa = 0 OR IdUsuarioResponsable IS NOT NULL OR IdCargoResponsable IS NOT NULL))
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones',
        @level1type=N'TABLE', @level1name=N'ReglaNegocio';

    -- Antes de la politica: con ella solo se ve y se escribe la entidad de la sesion
    INSERT Notificaciones.ReglaNegocio (IdEntidad, Codigo, Umbral, FrecuenciaMinutos)
    SELECT e.IdEntidad, r.Codigo, r.Umbral, r.FrecuenciaMinutos
    FROM Organizacion.Entidad AS e
    CROSS JOIN (VALUES
        ('SALDO_NEGATIVO', 0, 60),
        ('SALDO_BOVEDA_BAJO', 100, 60),
        ('LIMITE_SUPERADO', 100, 60),
        ('EXCEPCION_VENCIDA', 0, 60),
        ('POLIZA_POR_CADUCAR', 30, 1440)
    ) AS r(Codigo, Umbral, FrecuenciaMinutos);
END;

IF OBJECT_ID(N'Notificaciones.AlertaNegocio', N'U') IS NULL
BEGIN
    CREATE TABLE Notificaciones.AlertaNegocio (
        IdEntidad smallint NOT NULL CONSTRAINT DF_AlertaNegocio_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdAlerta bigint IDENTITY NOT NULL,
        CodigoRegla varchar(40) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Referencia varchar(60) COLLATE Latin1_General_100_BIN2 NOT NULL, -- CUENTA:12, BOVEDA:5
        ValorObservado decimal(18,2) NOT NULL,
        UmbralAplicado decimal(18,2) NOT NULL,
        IdUsuarioResponsable int NULL,
        IdCargoResponsable int NULL,
        Estado varchar(12) COLLATE Latin1_General_100_BIN2 NOT NULL
            CONSTRAINT DF_AlertaNegocio_Estado DEFAULT ('Pendiente'),
        Vigente bit NOT NULL CONSTRAINT DF_AlertaNegocio_Vigente DEFAULT (1),
        Cerrada bit NOT NULL CONSTRAINT DF_AlertaNegocio_Cerrada DEFAULT (0),
        CreadaUtc datetime2(3) NOT NULL
            CONSTRAINT DF_AlertaNegocio_Creada DEFAULT (SYSUTCDATETIME()),
        TraceId varchar(64) NOT NULL,
        Version int NOT NULL CONSTRAINT DF_AlertaNegocio_Version DEFAULT (1),
        CONSTRAINT PK_AlertaNegocio PRIMARY KEY (IdEntidad, IdAlerta),
        CONSTRAINT FK_AlertaNegocio_Regla FOREIGN KEY (IdEntidad, CodigoRegla)
            REFERENCES Notificaciones.ReglaNegocio (IdEntidad, Codigo),
        CONSTRAINT CK_AlertaNegocio_Estado CHECK (Estado IN ('Pendiente', 'EnAtencion', 'Atendida')),
        CONSTRAINT CK_AlertaNegocio_Responsable CHECK (
            (IdUsuarioResponsable IS NULL AND IdCargoResponsable IS NOT NULL)
            OR (IdUsuarioResponsable IS NOT NULL AND IdCargoResponsable IS NULL)),
        CONSTRAINT CK_AlertaNegocio_Cerrada CHECK (
            Cerrada = CASE WHEN Estado = 'Atendida' AND Vigente = 0 THEN 1 ELSE 0 END)
    );
    -- Una sola alerta sin cerrar por regla y objeto
    CREATE UNIQUE INDEX UX_AlertaNegocio_Abierta ON Notificaciones.AlertaNegocio
        (IdEntidad, CodigoRegla, Referencia) WHERE Cerrada = 0;
    CREATE INDEX IX_AlertaNegocio_Estado ON Notificaciones.AlertaNegocio (IdEntidad, Estado);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones',
        @level1type=N'TABLE', @level1name=N'AlertaNegocio';
END;

IF OBJECT_ID(N'Notificaciones.AlertaNegocioHistorial', N'U') IS NULL
BEGIN
    CREATE TABLE Notificaciones.AlertaNegocioHistorial (
        IdEntidad smallint NOT NULL CONSTRAINT DF_AlertaNegocioHistorial_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdHistorial bigint IDENTITY NOT NULL,
        IdAlerta bigint NOT NULL,
        Accion varchar(12) COLLATE Latin1_General_100_BIN2 NOT NULL,
        IdUsuario int NOT NULL, -- quien actua; SeguridadDB: Organizacion.Usuarios
        Comentario nvarchar(500) NULL,
        IdUsuarioAnterior int NULL,
        IdCargoAnterior int NULL,
        IdUsuarioNuevo int NULL,
        IdCargoNuevo int NULL,
        FechaUtc datetime2(3) NOT NULL
            CONSTRAINT DF_AlertaNegocioHistorial_Fecha DEFAULT (SYSUTCDATETIME()),
        TraceId varchar(64) NOT NULL,
        CONSTRAINT PK_AlertaNegocioHistorial PRIMARY KEY (IdEntidad, IdHistorial),
        CONSTRAINT FK_AlertaNegocioHistorial_Alerta FOREIGN KEY (IdEntidad, IdAlerta)
            REFERENCES Notificaciones.AlertaNegocio (IdEntidad, IdAlerta),
        CONSTRAINT CK_AlertaNegocioHistorial_Accion CHECK (
            Accion IN ('Tomada', 'Atendida', 'Reasignada')),
        CONSTRAINT CK_AlertaNegocioHistorial_Comentario CHECK (
            Accion <> 'Atendida' OR (Comentario IS NOT NULL AND LEN(Comentario) > 0)),
        CONSTRAINT CK_AlertaNegocioHistorial_Responsables CHECK (
            (Accion <> 'Reasignada'
             AND IdUsuarioAnterior IS NULL AND IdCargoAnterior IS NULL
             AND IdUsuarioNuevo IS NULL AND IdCargoNuevo IS NULL)
            OR (Accion = 'Reasignada'
                AND ((IdUsuarioAnterior IS NULL AND IdCargoAnterior IS NOT NULL)
                     OR (IdUsuarioAnterior IS NOT NULL AND IdCargoAnterior IS NULL))
                AND ((IdUsuarioNuevo IS NULL AND IdCargoNuevo IS NOT NULL)
                     OR (IdUsuarioNuevo IS NOT NULL AND IdCargoNuevo IS NULL))))
    );
    CREATE INDEX IX_AlertaNegocioHistorial_Alerta
        ON Notificaciones.AlertaNegocioHistorial (IdEntidad, IdAlerta, IdHistorial);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones',
        @level1type=N'TABLE', @level1name=N'AlertaNegocioHistorial';
END;

IF OBJECT_ID(N'Notificaciones.trg_AlertaNegocioHistorial_Inmutable', N'TR') IS NULL
EXEC(N'
CREATE TRIGGER Notificaciones.trg_AlertaNegocioHistorial_Inmutable
ON Notificaciones.AlertaNegocioHistorial
AFTER UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM deleted)
        THROW 57952, ''El historial de una alerta no se modifica ni se elimina.'', 1;
END;
');

IF NOT EXISTS (SELECT 1 FROM sys.security_predicates
               WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones')
                 AND target_object_id = OBJECT_ID(N'Notificaciones.ReglaNegocio'))
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Notificaciones
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.ReglaNegocio,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.ReglaNegocio;');
IF NOT EXISTS (SELECT 1 FROM sys.security_predicates
               WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones')
                 AND target_object_id = OBJECT_ID(N'Notificaciones.AlertaNegocio'))
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Notificaciones
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.AlertaNegocio,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.AlertaNegocio;');
IF NOT EXISTS (SELECT 1 FROM sys.security_predicates
               WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones')
                 AND target_object_id = OBJECT_ID(N'Notificaciones.AlertaNegocioHistorial'))
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Notificaciones
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.AlertaNegocioHistorial,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.AlertaNegocioHistorial;');
IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones') AND operation IS NULL
      AND predicate_type_desc IN ('FILTER','BLOCK')
      AND target_object_id IN (OBJECT_ID(N'Notificaciones.ReglaNegocio'),
                               OBJECT_ID(N'Notificaciones.AlertaNegocio'),
                               OBJECT_ID(N'Notificaciones.AlertaNegocioHistorial'))) <> 6
    THROW 57954, N'Falta aislamiento de las alertas de negocio.', 1;

-- INSERT de reglas: la siembra de una entidad nueva. De una alerta no cambian regla, objeto ni origen
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    EXEC(N'GRANT SELECT, INSERT, UPDATE ON Notificaciones.ReglaNegocio TO multientidad_aplicacion;
           GRANT SELECT, INSERT ON Notificaciones.AlertaNegocio TO multientidad_aplicacion;
           GRANT UPDATE ON Notificaciones.AlertaNegocio
               (ValorObservado, UmbralAplicado, IdUsuarioResponsable, IdCargoResponsable,
                Estado, Vigente, Cerrada, Version)
               TO multientidad_aplicacion;
           GRANT SELECT, INSERT ON Notificaciones.AlertaNegocioHistorial TO multientidad_aplicacion;');
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
