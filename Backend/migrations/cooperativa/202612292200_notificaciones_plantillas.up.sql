-- multientidad: una-vez
/* NOT-I02.1 (#840) · Plantillas de avisos con versiones, contenido por canal, preferencias y
   altas o bajas de envíos del cliente. Requiere 202612281200. Lo aprobado y lo enviado no se
   modifica. Repetible. Reversión: .down.sql (se niega si hay datos). */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 59100, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Notificaciones.Envio', N'U') IS NULL
   OR NOT EXISTS (SELECT 1 FROM sys.security_policies
                  WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones') AND is_enabled = 1)
    THROW 59100, N'Se requiere la migracion de envios con su aislamiento activo.', 1;

BEGIN TRANSACTION;

IF OBJECT_ID(N'Notificaciones.Plantilla', N'U') IS NULL
BEGIN
    CREATE TABLE Notificaciones.Plantilla (
        IdEntidad smallint NOT NULL CONSTRAINT DF_Plantilla_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdPlantilla int IDENTITY(1,1) NOT NULL,
        Evento varchar(40) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Canal varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Segmento varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL,
        CreadoUtc datetime2(3) NOT NULL CONSTRAINT DF_Plantilla_Creado DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_Plantilla PRIMARY KEY (IdEntidad, IdPlantilla),
        CONSTRAINT UQ_Plantilla_Combinacion UNIQUE (IdEntidad, Evento, Canal, Segmento),
        CONSTRAINT CK_Plantilla_Evento CHECK (LEN(Evento) > 0),
        CONSTRAINT CK_Plantilla_Canal CHECK (Canal IN ('APP','SMS','CORREO','WHATSAPP')),
        CONSTRAINT CK_Plantilla_Segmento CHECK (Segmento IN ('TODOS','NATURAL','JURIDICO'))
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones', @level1type=N'TABLE', @level1name=N'Plantilla';
END;

IF OBJECT_ID(N'Notificaciones.PlantillaVersion', N'U') IS NULL
BEGIN
    -- VigenciaDesde y VigenciaHasta: lo pedido. InicioUtc y FinUtc: lo que rige tras aprobar.
    CREATE TABLE Notificaciones.PlantillaVersion (
        IdEntidad smallint NOT NULL CONSTRAINT DF_PlantillaVersion_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdVersion int IDENTITY(1,1) NOT NULL,
        IdPlantilla int NOT NULL,
        Numero int NOT NULL,
        Asunto nvarchar(150) NOT NULL,
        Cuerpo nvarchar(2000) NOT NULL,
        VigenciaDesde date NULL,
        VigenciaHasta date NULL,
        Estado varchar(12) COLLATE Latin1_General_100_BIN2 NOT NULL
            CONSTRAINT DF_PlantillaVersion_Estado DEFAULT 'Borrador',
        MotivoRechazo nvarchar(300) NULL,
        CreadoPor int NOT NULL,
        CreadoUtc datetime2(3) NOT NULL
            CONSTRAINT DF_PlantillaVersion_Creado DEFAULT SYSUTCDATETIME(),
        AprobadoPor int NULL,
        AprobadoUtc datetime2(3) NULL,
        InicioUtc datetime2(3) NULL,
        FinUtc datetime2(3) NULL,
        CONSTRAINT PK_PlantillaVersion PRIMARY KEY (IdEntidad, IdVersion),
        CONSTRAINT UQ_PlantillaVersion_Numero UNIQUE (IdEntidad, IdPlantilla, Numero),
        CONSTRAINT FK_PlantillaVersion_Plantilla FOREIGN KEY (IdEntidad, IdPlantilla)
            REFERENCES Notificaciones.Plantilla(IdEntidad, IdPlantilla),
        CONSTRAINT CK_PlantillaVersion_Numero CHECK (Numero > 0),
        CONSTRAINT CK_PlantillaVersion_Texto CHECK (LEN(Asunto) > 0 AND LEN(Cuerpo) > 0),
        CONSTRAINT CK_PlantillaVersion_Vigencia CHECK (
            VigenciaDesde IS NULL OR VigenciaHasta IS NULL OR VigenciaHasta >= VigenciaDesde),
        CONSTRAINT CK_PlantillaVersion_Estado CHECK (
            Estado IN ('Borrador','EnAprobacion','Aprobada','Descartada')),
        -- La aprueba otra persona y solo lo aprobado tiene vigencia efectiva
        CONSTRAINT CK_PlantillaVersion_Aprobacion CHECK (
            (Estado = 'Aprobada' AND AprobadoPor IS NOT NULL AND AprobadoPor <> CreadoPor
             AND AprobadoUtc IS NOT NULL AND InicioUtc IS NOT NULL
             AND (FinUtc IS NULL OR FinUtc >= InicioUtc))
            OR (Estado <> 'Aprobada' AND AprobadoPor IS NULL AND AprobadoUtc IS NULL
                AND InicioUtc IS NULL AND FinUtc IS NULL))
    );
    CREATE UNIQUE INDEX UX_PlantillaVersion_Vigente
        ON Notificaciones.PlantillaVersion(IdEntidad, IdPlantilla)
        WHERE Estado = 'Aprobada' AND FinUtc IS NULL;
    CREATE UNIQUE INDEX UX_PlantillaVersion_Abierta
        ON Notificaciones.PlantillaVersion(IdEntidad, IdPlantilla)
        WHERE Estado IN ('Borrador','EnAprobacion');
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones', @level1type=N'TABLE', @level1name=N'PlantillaVersion';
END;

IF OBJECT_ID(N'Notificaciones.PlantillaAdjunto', N'U') IS NULL
BEGIN
    -- El archivo vive cifrado en el almacén de documentos; aquí, su referencia.
    CREATE TABLE Notificaciones.PlantillaAdjunto (
        IdEntidad smallint NOT NULL CONSTRAINT DF_PlantillaAdjunto_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdAdjunto int IDENTITY(1,1) NOT NULL,
        IdVersion int NOT NULL,
        Nombre nvarchar(150) NOT NULL,
        Clave varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Sha256 char(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Tamano int NOT NULL,
        CreadoUtc datetime2(3) NOT NULL
            CONSTRAINT DF_PlantillaAdjunto_Creado DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_PlantillaAdjunto PRIMARY KEY (IdEntidad, IdAdjunto),
        CONSTRAINT UQ_PlantillaAdjunto_Archivo UNIQUE (IdEntidad, IdVersion, Sha256),
        CONSTRAINT FK_PlantillaAdjunto_Version FOREIGN KEY (IdEntidad, IdVersion)
            REFERENCES Notificaciones.PlantillaVersion(IdEntidad, IdVersion),
        CONSTRAINT CK_PlantillaAdjunto_Tamano CHECK (Tamano > 0)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones', @level1type=N'TABLE', @level1name=N'PlantillaAdjunto';
END;

IF OBJECT_ID(N'Notificaciones.EnvioComposicion', N'U') IS NULL
BEGIN
    -- Monto del hecho (lo compara el mínimo del cliente), por qué no se usó una plantilla y
    -- el trace ID de la operación que lo originó: el envío ocurre después, en otro hilo.
    CREATE TABLE Notificaciones.EnvioComposicion (
        IdEntidad smallint NOT NULL CONSTRAINT DF_EnvioComposicion_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdEnvio bigint NOT NULL,
        Monto decimal(18,2) NULL,
        MotivoSinPlantilla varchar(40) COLLATE Latin1_General_100_BIN2 NULL,
        Traza varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        CONSTRAINT PK_EnvioComposicion PRIMARY KEY (IdEntidad, IdEnvio),
        CONSTRAINT FK_EnvioComposicion_Envio FOREIGN KEY (IdEntidad, IdEnvio)
            REFERENCES Notificaciones.Envio(IdEntidad, IdEnvio),
        CONSTRAINT CK_EnvioComposicion_Monto CHECK (Monto IS NULL OR Monto >= 0)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones', @level1type=N'TABLE', @level1name=N'EnvioComposicion';
END;

IF OBJECT_ID(N'Notificaciones.EnvioContenido', N'U') IS NULL
BEGIN
    -- El texto exacto de cada canal y la versión de plantilla que lo produjo.
    CREATE TABLE Notificaciones.EnvioContenido (
        IdEntidad smallint NOT NULL CONSTRAINT DF_EnvioContenido_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdEnvio bigint NOT NULL,
        Canal varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL,
        IdVersion int NOT NULL,
        Asunto nvarchar(150) NOT NULL,
        Texto nvarchar(2000) NOT NULL,
        CONSTRAINT PK_EnvioContenido PRIMARY KEY (IdEntidad, IdEnvio, Canal),
        CONSTRAINT FK_EnvioContenido_Envio FOREIGN KEY (IdEntidad, IdEnvio)
            REFERENCES Notificaciones.Envio(IdEntidad, IdEnvio),
        CONSTRAINT FK_EnvioContenido_Version FOREIGN KEY (IdEntidad, IdVersion)
            REFERENCES Notificaciones.PlantillaVersion(IdEntidad, IdVersion),
        CONSTRAINT CK_EnvioContenido_Canal CHECK (Canal IN ('APP','SMS','CORREO','WHATSAPP'))
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones', @level1type=N'TABLE', @level1name=N'EnvioContenido';
END;

IF OBJECT_ID(N'Notificaciones.PreferenciaAviso', N'U') IS NULL
BEGIN
    -- Solo para avisos informativos y comerciales. Sin fila, el canal vale sin restricciones.
    CREATE TABLE Notificaciones.PreferenciaAviso (
        IdEntidad smallint NOT NULL CONSTRAINT DF_PreferenciaAviso_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdCliente int NOT NULL,
        Canal varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Activo bit NOT NULL,
        HoraDesde time(0) NULL,
        HoraHasta time(0) NULL,
        MontoMinimo decimal(18,2) NULL,
        ActualizadoPor int NOT NULL,
        ActualizadoUtc datetime2(3) NOT NULL
            CONSTRAINT DF_PreferenciaAviso_Actualizado DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_PreferenciaAviso PRIMARY KEY (IdEntidad, IdCliente, Canal),
        CONSTRAINT FK_PreferenciaAviso_Cliente FOREIGN KEY (IdCliente, IdEntidad)
            REFERENCES Clientes.Cliente(IdCliente, IdEntidad),
        CONSTRAINT CK_PreferenciaAviso_Canal CHECK (Canal IN ('APP','SMS','CORREO','WHATSAPP')),
        CONSTRAINT CK_PreferenciaAviso_Horario CHECK (
            (HoraDesde IS NULL AND HoraHasta IS NULL)
            OR (HoraDesde IS NOT NULL AND HoraHasta IS NOT NULL AND HoraDesde <> HoraHasta)),
        CONSTRAINT CK_PreferenciaAviso_Monto CHECK (MontoMinimo IS NULL OR MontoMinimo > 0)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones', @level1type=N'TABLE', @level1name=N'PreferenciaAviso';
END;

IF OBJECT_ID(N'Notificaciones.Suscripcion', N'U') IS NULL
BEGIN
    -- Historial de altas, confirmaciones, bajas y oposiciones. Rige la última fila.
    CREATE TABLE Notificaciones.Suscripcion (
        IdEntidad smallint NOT NULL CONSTRAINT DF_Suscripcion_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdSuscripcion bigint IDENTITY(1,1) NOT NULL,
        IdCliente int NOT NULL,
        TipoEnvio varchar(12) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Accion varchar(12) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Medio varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Referencia nvarchar(100) NULL,
        VersionTexto nvarchar(80) NULL,
        Otorgante varchar(13) COLLATE Latin1_General_100_BIN2 NULL,
        IdRepresentante int NULL,
        RegistradoPor int NOT NULL,
        RegistradoUtc datetime2(3) NOT NULL
            CONSTRAINT DF_Suscripcion_Registrado DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_Suscripcion PRIMARY KEY (IdEntidad, IdSuscripcion),
        CONSTRAINT FK_Suscripcion_Cliente FOREIGN KEY (IdCliente, IdEntidad)
            REFERENCES Clientes.Cliente(IdCliente, IdEntidad),
        CONSTRAINT CK_Suscripcion_Tipo CHECK (TipoEnvio IN ('INFORMATIVO','COMERCIAL')),
        CONSTRAINT CK_Suscripcion_Accion CHECK (Accion IN ('ALTA','CONFIRMACION','BAJA','OPOSICION')),
        CONSTRAINT CK_Suscripcion_Medio CHECK (
            Medio IN ('OFICINA','TELEFONO','CORREO','APP','WHATSAPP','SMS')),
        CONSTRAINT FK_Suscripcion_Representante FOREIGN KEY (IdRepresentante, IdEntidad)
            REFERENCES Clientes.Cliente(IdCliente, IdEntidad),
        CONSTRAINT CK_Suscripcion_Otorgante CHECK (Otorgante IN ('TITULAR','REPRESENTANTE')),
        CONSTRAINT CK_Suscripcion_Representante CHECK (
            IdRepresentante IS NULL
            OR (Otorgante IS NOT NULL AND Otorgante = 'REPRESENTANTE' AND IdRepresentante <> IdCliente)),
        -- Una autorizacion comercial guarda que texto se acepto y quien lo acepto
        CONSTRAINT CK_Suscripcion_Autorizacion CHECK (
            TipoEnvio <> 'COMERCIAL' OR Accion NOT IN ('ALTA','CONFIRMACION')
            OR (Referencia IS NOT NULL AND VersionTexto IS NOT NULL AND Otorgante IS NOT NULL))
    );
    CREATE INDEX IX_Suscripcion_Cliente
        ON Notificaciones.Suscripcion(IdEntidad, IdCliente, TipoEnvio, IdSuscripcion);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones', @level1type=N'TABLE', @level1name=N'Suscripcion';
END;

EXEC(N'
CREATE OR ALTER TRIGGER Notificaciones.trg_PlantillaVersion_Reglas
ON Notificaciones.PlantillaVersion
AFTER INSERT, UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM deleted) AND NOT EXISTS (SELECT 1 FROM inserted)
        THROW 59101, ''Las versiones de una plantilla no se eliminan.'', 1;
    IF EXISTS (SELECT 1 FROM deleted WHERE Estado = ''Descartada'')
        THROW 59101, ''Una version descartada no se modifica.'', 1;
    -- De lo aprobado solo se adelanta el fin de su vigencia
    IF EXISTS (
        SELECT IdEntidad, IdVersion, IdPlantilla, Numero, CONVERT(varbinary(max), Asunto),
               CONVERT(varbinary(max), Cuerpo), VigenciaDesde, VigenciaHasta, Estado, CreadoPor,
               CreadoUtc, AprobadoPor, AprobadoUtc, InicioUtc
        FROM deleted WHERE Estado = ''Aprobada''
        EXCEPT
        SELECT IdEntidad, IdVersion, IdPlantilla, Numero, CONVERT(varbinary(max), Asunto),
               CONVERT(varbinary(max), Cuerpo), VigenciaDesde, VigenciaHasta, Estado, CreadoPor,
               CreadoUtc, AprobadoPor, AprobadoUtc, InicioUtc
        FROM inserted
    ) OR EXISTS (
        SELECT 1 FROM deleted d
        JOIN inserted i ON i.IdEntidad = d.IdEntidad AND i.IdVersion = d.IdVersion
        WHERE d.Estado = ''Aprobada'' AND d.FinUtc IS NOT NULL
          AND (i.FinUtc IS NULL OR i.FinUtc > d.FinUtc)
    )
        THROW 59101, ''Una version aprobada no se modifica.'', 1;
    IF EXISTS (
        SELECT 1 FROM inserted i
        JOIN Notificaciones.PlantillaVersion o
          ON o.IdEntidad = i.IdEntidad AND o.IdPlantilla = i.IdPlantilla AND o.IdVersion <> i.IdVersion
        WHERE i.Estado = ''Aprobada'' AND o.Estado = ''Aprobada''
          AND (i.FinUtc IS NULL OR i.FinUtc > i.InicioUtc)
          AND (o.FinUtc IS NULL OR o.FinUtc > o.InicioUtc)
          AND (o.FinUtc IS NULL OR i.InicioUtc < o.FinUtc)
          AND (i.FinUtc IS NULL OR o.InicioUtc < i.FinUtc)
    )
        THROW 59102, ''Ya hay una version vigente en esas fechas.'', 1;
END;
');

EXEC(N'
CREATE OR ALTER TRIGGER Notificaciones.trg_PlantillaAdjunto_Reglas
ON Notificaciones.PlantillaAdjunto
AFTER INSERT, UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM inserted) AND EXISTS (SELECT 1 FROM deleted)
        THROW 59101, ''Un adjunto no se modifica: se quita y se agrega otro.'', 1;
    IF EXISTS (
        SELECT 1 FROM (SELECT IdEntidad, IdVersion FROM inserted
                       UNION ALL SELECT IdEntidad, IdVersion FROM deleted) a
        JOIN Notificaciones.PlantillaVersion v
          ON v.IdEntidad = a.IdEntidad AND v.IdVersion = a.IdVersion
        WHERE v.Estado <> ''Borrador''
    )
        THROW 59101, ''Los adjuntos solo cambian mientras la version es un borrador.'', 1;
END;
');

EXEC(N'
CREATE OR ALTER TRIGGER Notificaciones.trg_EnvioComposicion_Inmutable
ON Notificaciones.EnvioComposicion
AFTER UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM deleted)
        THROW 59101, ''El contenido de un envio no se modifica.'', 1;
END;
');

EXEC(N'
CREATE OR ALTER TRIGGER Notificaciones.trg_EnvioContenido_Inmutable
ON Notificaciones.EnvioContenido
AFTER UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM deleted)
        THROW 59101, ''El contenido de un envio no se modifica.'', 1;
END;
');

EXEC(N'
CREATE OR ALTER TRIGGER Notificaciones.trg_Suscripcion_Inmutable
ON Notificaciones.Suscripcion
AFTER UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM deleted)
        THROW 59101, ''Las altas y bajas de envios no se modifican ni se eliminan.'', 1;
END;
');

DECLARE @tablas TABLE (Nombre sysname COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY);
INSERT @tablas (Nombre) VALUES
    (N'Plantilla'), (N'PlantillaVersion'), (N'PlantillaAdjunto'), (N'EnvioComposicion'),
    (N'EnvioContenido'), (N'PreferenciaAviso'), (N'Suscripcion');

IF NOT EXISTS (SELECT 1 FROM sys.security_predicates
               WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones')
                 AND target_object_id = OBJECT_ID(N'Notificaciones.Plantilla'))
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Notificaciones
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.Plantilla,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.Plantilla,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.PlantillaVersion,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.PlantillaVersion,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.PlantillaAdjunto,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.PlantillaAdjunto,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.EnvioComposicion,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.EnvioComposicion,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.EnvioContenido,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.EnvioContenido,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.PreferenciaAviso,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.PreferenciaAviso,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.Suscripcion,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.Suscripcion;');
IF (SELECT COUNT(*) FROM sys.security_predicates p
    JOIN @tablas t ON p.target_object_id = OBJECT_ID(N'Notificaciones.' + t.Nombre)
    WHERE p.object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones') AND p.operation IS NULL
      AND p.predicate_type_desc IN ('FILTER','BLOCK')) <> 14
    THROW 59103, N'Falta el aislamiento de plantillas o preferencias.', 1;

IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    EXEC(N'GRANT SELECT, INSERT ON Notificaciones.Plantilla TO multientidad_aplicacion;
           GRANT SELECT, INSERT, UPDATE ON Notificaciones.PlantillaVersion TO multientidad_aplicacion;
           GRANT SELECT, INSERT, DELETE ON Notificaciones.PlantillaAdjunto TO multientidad_aplicacion;
           GRANT SELECT, INSERT ON Notificaciones.EnvioComposicion TO multientidad_aplicacion;
           GRANT SELECT, INSERT ON Notificaciones.EnvioContenido TO multientidad_aplicacion;
           GRANT SELECT, INSERT, UPDATE ON Notificaciones.PreferenciaAviso TO multientidad_aplicacion;
           GRANT SELECT, INSERT ON Notificaciones.Suscripcion TO multientidad_aplicacion;');
COMMIT TRANSACTION;
