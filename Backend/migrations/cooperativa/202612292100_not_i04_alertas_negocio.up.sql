-- multientidad: una-vez
/* NOT-I04.1 (#848) · Reglas de alertas de negocio por entidad y sus alertas. Repetible.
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
IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones') AND operation IS NULL
      AND predicate_type_desc IN ('FILTER','BLOCK')
      AND target_object_id IN (OBJECT_ID(N'Notificaciones.ReglaNegocio'),
                               OBJECT_ID(N'Notificaciones.AlertaNegocio'))) <> 4
    THROW 57954, N'Falta aislamiento de las alertas de negocio.', 1;

-- INSERT de reglas: la siembra de una entidad nueva. De una alerta no cambian regla, objeto ni origen
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    EXEC(N'GRANT SELECT, INSERT, UPDATE ON Notificaciones.ReglaNegocio TO multientidad_aplicacion;
           GRANT SELECT, INSERT ON Notificaciones.AlertaNegocio TO multientidad_aplicacion;
           GRANT UPDATE ON Notificaciones.AlertaNegocio
               (ValorObservado, UmbralAplicado, IdUsuarioResponsable, IdCargoResponsable,
                Estado, Vigente, Cerrada, Version)
               TO multientidad_aplicacion;');
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
