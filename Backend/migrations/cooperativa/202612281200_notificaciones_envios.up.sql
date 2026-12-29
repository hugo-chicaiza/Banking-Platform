-- multientidad: una-vez
/* NOT-I01.1 (#836) · Envíos de avisos, sus intentos por canal, sus aplazamientos y el orden de canales.
   El contenido enviado no se modifica ni se borra; el destino se guarda enmascarado. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Aislamiento.fn_Filtro') IS NULL OR OBJECT_ID(N'Aislamiento.fn_Bloqueo') IS NULL
    THROW 57953, N'Se requieren las funciones de aislamiento por entidad.', 1;
IF OBJECT_ID(N'Parametros.Parametro', N'U') IS NULL
    THROW 57953, N'Falta el catalogo de parametros (E0-09).', 1;

BEGIN TRANSACTION;
IF SCHEMA_ID(N'Notificaciones') IS NULL
    EXEC(N'CREATE SCHEMA Notificaciones AUTHORIZATION dbo;');

IF OBJECT_ID(N'Notificaciones.Envio', N'U') IS NULL
BEGIN
    CREATE TABLE Notificaciones.Envio (
        IdEntidad smallint NOT NULL CONSTRAINT DF_Envio_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdEnvio bigint IDENTITY(1,1) NOT NULL,
        ClaveIdempotencia varchar(100) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Huella binary(32) NOT NULL,
        Evento varchar(40) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Categoria varchar(12) COLLATE Latin1_General_100_BIN2 NOT NULL,
        IdCliente int NULL,
        IdUsuario int NULL,
        RelacionDeuda varchar(10) COLLATE Latin1_General_100_BIN2 NULL,
        Remitente nvarchar(150) NOT NULL,
        Asunto nvarchar(150) NOT NULL,
        Texto nvarchar(2000) NOT NULL,
        VersionPlantilla varchar(60) COLLATE Latin1_General_100_BIN2 NULL,
        ViasMinimas tinyint NOT NULL,
        Estado varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL
            CONSTRAINT DF_Envio_Estado DEFAULT 'Pendiente',
        MotivoNoEnvio varchar(40) COLLATE Latin1_General_100_BIN2 NULL,
        Rondas smallint NOT NULL CONSTRAINT DF_Envio_Rondas DEFAULT 0,
        CreadoUtc datetime2(3) NOT NULL CONSTRAINT DF_Envio_Creado DEFAULT SYSUTCDATETIME(),
        ProximoUtc datetime2(3) NOT NULL CONSTRAINT DF_Envio_Proximo DEFAULT SYSUTCDATETIME(),
        Token uniqueidentifier NULL,
        VenceUtc datetime2(3) NULL,
        FinUtc datetime2(3) NULL,
        CONSTRAINT PK_Envio PRIMARY KEY (IdEntidad, IdEnvio),
        CONSTRAINT UQ_Envio_Clave UNIQUE (IdEntidad, ClaveIdempotencia),
        CONSTRAINT FK_Envio_Cliente FOREIGN KEY (IdCliente, IdEntidad)
            REFERENCES Clientes.Cliente(IdCliente, IdEntidad),
        CONSTRAINT CK_Envio_Clave CHECK (LEN(ClaveIdempotencia) > 0),
        CONSTRAINT CK_Envio_Destinatario CHECK (
            (IdCliente IS NOT NULL AND IdUsuario IS NULL)
            OR (IdCliente IS NULL AND IdUsuario IS NOT NULL)),
        CONSTRAINT CK_Envio_Categoria CHECK (
            Categoria IN ('SEGURIDAD','OPERACION','INFORMATIVO','COBRANZA','COMERCIAL')),
        CONSTRAINT CK_Envio_Vias CHECK (
            ViasMinimas BETWEEN 1 AND 4
            AND (ViasMinimas >= 2 OR Categoria NOT IN ('SEGURIDAD','OPERACION'))),
        CONSTRAINT CK_Envio_Cobranza CHECK (
            (Categoria = 'COBRANZA' AND IdCliente IS NOT NULL AND RelacionDeuda IS NOT NULL
             AND RelacionDeuda IN ('DEUDOR','CODEUDOR','GARANTE'))
            OR (Categoria <> 'COBRANZA' AND RelacionDeuda IS NULL)),
        CONSTRAINT CK_Envio_Estado CHECK (
            Estado IN ('Pendiente','EnCurso','Entregado','Parcial','Fallido','Omitido')),
        CONSTRAINT CK_Envio_Toma CHECK (
            (Estado = 'EnCurso' AND Token IS NOT NULL AND VenceUtc IS NOT NULL)
            OR (Estado <> 'EnCurso' AND Token IS NULL AND VenceUtc IS NULL)),
        CONSTRAINT CK_Envio_Fin CHECK (
            (Estado IN ('Pendiente','EnCurso') AND FinUtc IS NULL)
            OR (Estado NOT IN ('Pendiente','EnCurso') AND FinUtc IS NOT NULL))
    );
    CREATE INDEX IX_Envio_Cliente ON Notificaciones.Envio(IdEntidad, IdCliente, CreadoUtc);
    CREATE INDEX IX_Envio_Usuario ON Notificaciones.Envio(IdEntidad, IdUsuario, CreadoUtc);
    CREATE INDEX IX_Envio_Fecha ON Notificaciones.Envio(IdEntidad, CreadoUtc, IdEnvio);
    CREATE INDEX IX_Envio_Cola ON Notificaciones.Envio(IdEntidad, Estado, ProximoUtc)
        INCLUDE (VenceUtc);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones', @level1type=N'TABLE', @level1name=N'Envio';
END;

IF OBJECT_ID(N'Notificaciones.Intento', N'U') IS NULL
BEGIN
    CREATE TABLE Notificaciones.Intento (
        IdEntidad smallint NOT NULL CONSTRAINT DF_Intento_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdIntento bigint IDENTITY(1,1) NOT NULL,
        IdEnvio bigint NOT NULL,
        Canal varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Proveedor varchar(40) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Numero smallint NOT NULL,
        DestinoEnmascarado nvarchar(120) NOT NULL,
        Resultado varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL
            CONSTRAINT DF_Intento_Resultado DEFAULT 'EnCurso',
        Detalle varchar(40) COLLATE Latin1_General_100_BIN2 NULL,
        InicioUtc datetime2(3) NOT NULL CONSTRAINT DF_Intento_Inicio DEFAULT SYSUTCDATETIME(),
        FinUtc datetime2(3) NULL,
        CONSTRAINT PK_Intento PRIMARY KEY (IdEntidad, IdIntento),
        CONSTRAINT UQ_Intento_Numero UNIQUE (IdEntidad, IdEnvio, Canal, Numero),
        CONSTRAINT FK_Intento_Envio FOREIGN KEY (IdEntidad, IdEnvio)
            REFERENCES Notificaciones.Envio(IdEntidad, IdEnvio),
        CONSTRAINT CK_Intento_Canal CHECK (Canal IN ('APP','SMS','CORREO','WHATSAPP')),
        CONSTRAINT CK_Intento_Numero CHECK (Numero > 0),
        CONSTRAINT CK_Intento_Resultado CHECK (
            (Resultado = 'EnCurso' AND FinUtc IS NULL)
            OR (Resultado IN ('Entregado','Fallido') AND FinUtc IS NOT NULL))
    );
    -- Una sola entrega por canal: el mismo aviso no llega dos veces por la misma vía.
    CREATE UNIQUE INDEX UX_Intento_Entregado ON Notificaciones.Intento(IdEntidad, IdEnvio, Canal)
        WHERE Resultado = 'Entregado';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones', @level1type=N'TABLE', @level1name=N'Intento';
END;

IF OBJECT_ID(N'Notificaciones.Aplazamiento', N'U') IS NULL
BEGIN
    -- Por qué un envío no salió en su momento. Se conserva aunque después se entregue.
    CREATE TABLE Notificaciones.Aplazamiento (
        IdEntidad smallint NOT NULL CONSTRAINT DF_Aplazamiento_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdAplazamiento bigint IDENTITY(1,1) NOT NULL,
        IdEnvio bigint NOT NULL,
        Motivo varchar(40) COLLATE Latin1_General_100_BIN2 NOT NULL,
        RegistradoUtc datetime2(3) NOT NULL
            CONSTRAINT DF_Aplazamiento_Registrado DEFAULT SYSUTCDATETIME(),
        HastaUtc datetime2(3) NOT NULL,
        CONSTRAINT PK_Aplazamiento PRIMARY KEY (IdEntidad, IdAplazamiento),
        CONSTRAINT FK_Aplazamiento_Envio FOREIGN KEY (IdEntidad, IdEnvio)
            REFERENCES Notificaciones.Envio(IdEntidad, IdEnvio)
    );
    CREATE INDEX IX_Aplazamiento_Envio ON Notificaciones.Aplazamiento(IdEntidad, IdEnvio);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones', @level1type=N'TABLE', @level1name=N'Aplazamiento';
END;

IF OBJECT_ID(N'Notificaciones.OrdenCanal', N'U') IS NULL
BEGIN
    -- IdCliente nulo: vale para toda la entidad. Evento nulo: vale para todos los eventos.
    CREATE TABLE Notificaciones.OrdenCanal (
        IdEntidad smallint NOT NULL CONSTRAINT DF_OrdenCanal_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdOrdenCanal int IDENTITY(1,1) NOT NULL,
        IdCliente int NULL,
        Evento varchar(40) COLLATE Latin1_General_100_BIN2 NULL,
        Canal varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Prioridad tinyint NOT NULL,
        CONSTRAINT PK_OrdenCanal PRIMARY KEY (IdEntidad, IdOrdenCanal),
        CONSTRAINT UQ_OrdenCanal_Canal UNIQUE (IdEntidad, IdCliente, Evento, Canal),
        CONSTRAINT UQ_OrdenCanal_Prioridad UNIQUE (IdEntidad, IdCliente, Evento, Prioridad),
        CONSTRAINT FK_OrdenCanal_Cliente FOREIGN KEY (IdCliente, IdEntidad)
            REFERENCES Clientes.Cliente(IdCliente, IdEntidad),
        CONSTRAINT CK_OrdenCanal_Canal CHECK (Canal IN ('APP','SMS','CORREO','WHATSAPP')),
        CONSTRAINT CK_OrdenCanal_Prioridad CHECK (Prioridad BETWEEN 1 AND 4)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones', @level1type=N'TABLE', @level1name=N'OrdenCanal';
END;

-- La evidencia no se altera. Los textos se comparan en binario: un cambio de mayúsculas cuenta.
IF OBJECT_ID(N'Notificaciones.trg_Envio_Inmutable', N'TR') IS NULL
EXEC(N'
CREATE TRIGGER Notificaciones.trg_Envio_Inmutable
ON Notificaciones.Envio
AFTER UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
    IF NOT EXISTS (SELECT 1 FROM inserted)
        THROW 57951, ''Los envios de avisos no se eliminan.'', 1;
    IF EXISTS (SELECT 1 FROM deleted WHERE Estado NOT IN (''Pendiente'',''EnCurso''))
        THROW 57951, ''Un envio terminado no se modifica.'', 1;
    IF EXISTS (
        SELECT IdEntidad, IdEnvio, ClaveIdempotencia, Huella, Evento, Categoria, IdCliente, IdUsuario,
               RelacionDeuda, CONVERT(varbinary(max), Remitente), CONVERT(varbinary(max), Asunto),
               CONVERT(varbinary(max), Texto), VersionPlantilla, ViasMinimas, CreadoUtc
        FROM inserted
        EXCEPT
        SELECT IdEntidad, IdEnvio, ClaveIdempotencia, Huella, Evento, Categoria, IdCliente, IdUsuario,
               RelacionDeuda, CONVERT(varbinary(max), Remitente), CONVERT(varbinary(max), Asunto),
               CONVERT(varbinary(max), Texto), VersionPlantilla, ViasMinimas, CreadoUtc
        FROM deleted
    )
        THROW 57951, ''El contenido de un envio no se modifica.'', 1;
END;
');

IF OBJECT_ID(N'Notificaciones.trg_Intento_Inmutable', N'TR') IS NULL
EXEC(N'
CREATE TRIGGER Notificaciones.trg_Intento_Inmutable
ON Notificaciones.Intento
AFTER UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
    IF NOT EXISTS (SELECT 1 FROM inserted)
        THROW 57952, ''Los intentos de envio no se eliminan.'', 1;
    IF EXISTS (SELECT 1 FROM deleted WHERE Resultado <> ''EnCurso'')
        THROW 57952, ''Un intento terminado no se modifica.'', 1;
    IF EXISTS (
        SELECT IdEntidad, IdIntento, IdEnvio, Canal, Proveedor, Numero,
               CONVERT(varbinary(max), DestinoEnmascarado), InicioUtc
        FROM inserted
        EXCEPT
        SELECT IdEntidad, IdIntento, IdEnvio, Canal, Proveedor, Numero,
               CONVERT(varbinary(max), DestinoEnmascarado), InicioUtc
        FROM deleted
    )
        THROW 57952, ''Solo se registra el resultado de un intento.'', 1;
END;
');

IF OBJECT_ID(N'Notificaciones.trg_Aplazamiento_Inmutable', N'TR') IS NULL
EXEC(N'
CREATE TRIGGER Notificaciones.trg_Aplazamiento_Inmutable
ON Notificaciones.Aplazamiento
AFTER UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM deleted)
        THROW 57952, ''Los aplazamientos de un envio no se modifican ni se eliminan.'', 1;
END;
');

IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones'))
    EXEC(N'CREATE SECURITY POLICY Aislamiento.Entidad_Notificaciones
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.Envio,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.Envio,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.Intento,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.Intento,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.Aplazamiento,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.Aplazamiento,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.OrdenCanal,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.OrdenCanal
        WITH (STATE = ON, SCHEMABINDING = ON);');
IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones') AND is_enabled = 1)
   OR (SELECT COUNT(*) FROM sys.security_predicates
       WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones') AND operation IS NULL
         AND predicate_type_desc IN ('FILTER','BLOCK')
         AND target_object_id IN (OBJECT_ID(N'Notificaciones.Envio'),
                                  OBJECT_ID(N'Notificaciones.Intento'),
                                  OBJECT_ID(N'Notificaciones.Aplazamiento'),
                                  OBJECT_ID(N'Notificaciones.OrdenCanal'))) <> 8
    THROW 57954, N'Falta aislamiento de notificaciones.', 1;

IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    EXEC(N'GRANT SELECT, INSERT, UPDATE ON Notificaciones.Envio TO multientidad_aplicacion;
           GRANT SELECT, INSERT, UPDATE ON Notificaciones.Intento TO multientidad_aplicacion;
           GRANT SELECT, INSERT ON Notificaciones.Aplazamiento TO multientidad_aplicacion;
           GRANT SELECT ON Notificaciones.OrdenCanal TO multientidad_aplicacion;');

-- Sin valor guardado: 3 reintentos y canales simulados disponibles.
INSERT Parametros.Parametro
    (Clave, Modulo, Descripcion, TipoDato, ValorMinimo, ValorMaximo, EsSensible, AdmiteAgencia)
SELECT v.Clave, 'Notificaciones', v.Descripcion, v.TipoDato, v.Minimo, v.Maximo, 0, 0
FROM (VALUES
    ('NOT_REINTENTOS_POR_CANAL', N'Reintentos de un aviso antes de pasar al canal alterno', 'Entero', 0, 5),
    ('NOT_SIMULADOR_APP_DISPONIBLE', N'El simulador de avisos en la app responde', 'Booleano', NULL, NULL),
    ('NOT_SIMULADOR_SMS_DISPONIBLE', N'El simulador de SMS responde', 'Booleano', NULL, NULL),
    ('NOT_SIMULADOR_CORREO_DISPONIBLE', N'El simulador de correo responde', 'Booleano', NULL, NULL),
    ('NOT_SIMULADOR_WHATSAPP_DISPONIBLE', N'El simulador de WhatsApp responde', 'Booleano', NULL, NULL)
) AS v(Clave, Descripcion, TipoDato, Minimo, Maximo)
WHERE NOT EXISTS (
    SELECT 1 FROM Parametros.Parametro AS p WITH (UPDLOCK, HOLDLOCK)
    WHERE p.Clave = v.Clave COLLATE Latin1_General_100_BIN2
);
COMMIT TRANSACTION;
