-- multientidad: una-vez
-- CooperativaDB. Los instantes del canal se expresan en segundos Unix UTC.
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 58180, N'Confirme la base destino de SEG-I08.', 1;
IF COL_LENGTH(N'Clientes.Cliente',N'IdEntidad') IS NULL OR NOT EXISTS (
    SELECT 1 FROM sys.security_policies
    WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Clientes') AND is_enabled=1
)
    THROW 58181, N'Falta el aislamiento de Clientes en CooperativaDB.', 1;
BEGIN TRY
BEGIN TRANSACTION;

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Clientes.Cliente')
    AND name=N'UX_SegI08_ClienteEntidad')
    CREATE UNIQUE INDEX UX_SegI08_ClienteEntidad ON Clientes.Cliente(IdEntidad,IdCliente);

IF OBJECT_ID(N'Clientes.SocioAcceso', N'U') IS NULL
BEGIN
    CREATE TABLE Clientes.SocioAcceso (
        IdEntidad smallint NOT NULL DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdCliente int NOT NULL,
        Alias varchar(64) NOT NULL,
        DocumentoMac char(64) NOT NULL,
        Invitacion char(64) NULL, AltaHasta bigint NOT NULL, Clave varchar(255) NULL,
        Cambio bigint NULL, Compromiso bit NOT NULL DEFAULT 0,
        Fallos int NOT NULL DEFAULT 0, FallosCodigo int NOT NULL DEFAULT 0,
        Bloqueo bigint NULL, UltimoEnvio bigint NULL,
        Sesion char(64) NULL, Actividad bigint NULL, Dispositivo char(64) NULL,
        Celular varchar(512) NOT NULL, Correo varchar(768) NOT NULL,
        CONSTRAINT PK_SocioAcceso PRIMARY KEY (IdEntidad,IdCliente),
        CONSTRAINT UQ_SocioAcceso_Alias UNIQUE (IdEntidad,Alias),
        CONSTRAINT FK_SocioAcceso_Cliente FOREIGN KEY (IdEntidad,IdCliente)
            REFERENCES Clientes.Cliente(IdEntidad,IdCliente)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Clientes',
        @level1type=N'TABLE', @level1name=N'SocioAcceso';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Clientes.SocioAcceso,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Clientes.SocioAcceso;');
END;

IF OBJECT_ID(N'Clientes.SocioClaveAnterior', N'U') IS NULL
BEGIN
    CREATE TABLE Clientes.SocioClaveAnterior (
        IdEntidad smallint NOT NULL DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdCliente int NOT NULL,
        Id bigint IDENTITY NOT NULL, Clave varchar(255) NOT NULL, Cambio bigint NOT NULL,
        CONSTRAINT PK_SocioClaveAnterior PRIMARY KEY (IdEntidad,IdCliente,Id),
        CONSTRAINT FK_SocioClaveAnterior_Acceso FOREIGN KEY (IdEntidad,IdCliente)
            REFERENCES Clientes.SocioAcceso(IdEntidad,IdCliente)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Clientes',
        @level1type=N'TABLE', @level1name=N'SocioClaveAnterior';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Clientes.SocioClaveAnterior,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Clientes.SocioClaveAnterior;');
END;

IF OBJECT_ID(N'Clientes.SocioDispositivo', N'U') IS NULL
BEGIN
    CREATE TABLE Clientes.SocioDispositivo (
        IdEntidad smallint NOT NULL DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdCliente int NOT NULL,
        Huella char(64) NOT NULL, Alta bigint NOT NULL, Cambio bigint NOT NULL,
        UltimoUso bigint NOT NULL, Revocado bigint NULL, Origen varchar(32) NOT NULL,
        CONSTRAINT PK_SocioDispositivo PRIMARY KEY (IdEntidad,IdCliente,Huella),
        CONSTRAINT FK_SocioDispositivo_Acceso FOREIGN KEY (IdEntidad,IdCliente)
            REFERENCES Clientes.SocioAcceso(IdEntidad,IdCliente)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Clientes',
        @level1type=N'TABLE', @level1name=N'SocioDispositivo';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Clientes.SocioDispositivo,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Clientes.SocioDispositivo;');
END;

IF OBJECT_ID(N'Clientes.SocioRestriccion', N'U') IS NULL
BEGIN
    CREATE TABLE Clientes.SocioRestriccion (
        IdEntidad smallint NOT NULL DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdCliente int NOT NULL,
        Id bigint IDENTITY NOT NULL, Motivo varchar(40) NOT NULL,
        Desde bigint NOT NULL, Hasta bigint NOT NULL,
        CONSTRAINT CK_SocioRestriccion_Vigencia CHECK (Hasta > Desde),
        CONSTRAINT PK_SocioRestriccion PRIMARY KEY (IdEntidad,IdCliente,Id),
        CONSTRAINT FK_SocioRestriccion_Acceso FOREIGN KEY (IdEntidad,IdCliente)
            REFERENCES Clientes.SocioAcceso(IdEntidad,IdCliente)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Clientes',
        @level1type=N'TABLE', @level1name=N'SocioRestriccion';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Clientes.SocioRestriccion,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Clientes.SocioRestriccion;');
END;

IF OBJECT_ID(N'Clientes.SocioReto', N'U') IS NULL
BEGIN
    CREATE TABLE Clientes.SocioReto (
        IdEntidad smallint NOT NULL DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdCliente int NOT NULL,
        Referencia char(64) NOT NULL, Accion varchar(20) NOT NULL,
        CodigoMac char(64) NOT NULL, ExtraMac char(64) NULL, Vence bigint NOT NULL,
        ExtraVence bigint NULL, Datos varchar(2048) NOT NULL,
        Vinculo char(64) NULL, Equipo char(64) NOT NULL,
        CONSTRAINT PK_SocioReto PRIMARY KEY (IdEntidad,IdCliente),
        CONSTRAINT UQ_SocioReto_Referencia UNIQUE (IdEntidad,Referencia),
        CONSTRAINT FK_SocioReto_Acceso FOREIGN KEY (IdEntidad,IdCliente)
            REFERENCES Clientes.SocioAcceso(IdEntidad,IdCliente)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Clientes',
        @level1type=N'TABLE', @level1name=N'SocioReto';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Clientes.SocioReto,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Clientes.SocioReto;');
END;

IF OBJECT_ID(N'Clientes.SocioEvento', N'U') IS NULL
BEGIN
    CREATE TABLE Clientes.SocioEvento (
        IdEntidad smallint NOT NULL DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdCliente int NOT NULL,
        Id bigint IDENTITY NOT NULL, Evento varchar(48) NOT NULL,
        Instante bigint NOT NULL, Referencia char(64) NULL,
        CONSTRAINT PK_SocioEvento PRIMARY KEY (IdEntidad,IdCliente,Id),
        CONSTRAINT FK_SocioEvento_Acceso FOREIGN KEY (IdEntidad,IdCliente)
            REFERENCES Clientes.SocioAcceso(IdEntidad,IdCliente)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Clientes',
        @level1type=N'TABLE', @level1name=N'SocioEvento';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Clientes.SocioEvento,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Clientes.SocioEvento;');
END;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
