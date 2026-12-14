SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58210, N'Confirme la base destino interbancaria.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Cuentas.Cuenta', N'U') IS NULL OR OBJECT_ID(N'Contabilidad.AsientoContable', N'U') IS NULL
    OR OBJECT_ID(N'Organizacion.Agencia', N'U') IS NULL
    THROW 58211, N'Faltan las dependencias de CooperativaDB.', 1;

DECLARE @Objetos int = 0;
SELECT @Objetos = COUNT(*) FROM (VALUES
    (N'Catalogo.InstitucionFinanciera'),
    (N'Transacciones.LoteInterbancario'),
    (N'Transacciones.OrdenInterbancaria'),
    (N'Transacciones.TransferenciaRecibida'),
    (N'Transacciones.InterbancariaEvento'),
    (N'Transacciones.InterbancariaEfecto'),
    (N'Transacciones.InterbancariaTrabajo'),
    (N'Transacciones.InterbancariaConfiguracion')
) AS o(Nombre) WHERE OBJECT_ID(o.Nombre, N'U') IS NOT NULL;
IF @Objetos = 8 AND COL_LENGTH('Transacciones.InterbancariaTrabajo', 'Token') IS NOT NULL
    AND COL_LENGTH('Transacciones.OrdenInterbancaria', 'Huella') = 32
    AND COL_LENGTH('Transacciones.InterbancariaEfecto', 'Etapa') IS NOT NULL
BEGIN
    COMMIT TRANSACTION;
    RETURN;
END;
IF @Objetos <> 0
    THROW 58211, N'Instalación interbancaria parcial o incompatible.', 1;

CREATE TABLE Catalogo.InstitucionFinanciera (
    IdInstitucion int IDENTITY PRIMARY KEY,
    Codigo varchar(20) COLLATE Latin1_General_100_BIN2 NOT NULL UNIQUE,
    Nombre nvarchar(150) NOT NULL,
    Activa bit NOT NULL DEFAULT 1
);
CREATE TABLE Transacciones.LoteInterbancario (
    IdLote bigint IDENTITY PRIMARY KEY,
    IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    IdAgencia char(3) NOT NULL REFERENCES Organizacion.Agencia(IdAgencia),
    Sentido char(1) NOT NULL CHECK (Sentido IN ('S','E')),
    Estado varchar(12) NOT NULL CHECK (Estado IN ('Validado','Pendiente','Aprobado','Generado','Aplicado','Rechazado','Cancelado')),
    Clave varchar(80) COLLATE Latin1_General_100_BIN2 NOT NULL,
    FechaCorte datetime2(7) NOT NULL,
    IdFechaContable int NOT NULL REFERENCES Contabilidad.FechaContable(IdFechaContable),
    VersionFormato varchar(30) NOT NULL,
    Cantidad int NOT NULL CHECK (Cantidad > 0),
    MontoTotal decimal(18,2) NOT NULL CHECK (MontoTotal > 0),
    Archivo varbinary(max) NOT NULL CHECK (DATALENGTH(Archivo) > 0),
    HashArchivo AS CONVERT(binary(32), HASHBYTES('SHA2_256', Archivo)) PERSISTED,
    CreadoPor varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    FechaCreacion datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME(),
    Version rowversion NOT NULL,
    CONSTRAINT CK_TIB_Lote_Estado CHECK (
        (Sentido='S' AND Estado='Generado') OR (Sentido='E' AND Estado<>'Generado')),
    CONSTRAINT UQ_TIB_Lote_Alcance UNIQUE (IdLote, IdOrganizacion, IdAgencia, Sentido),
    CONSTRAINT UQ_TIB_Lote_Clave UNIQUE (IdOrganizacion, IdAgencia, Sentido, Clave)
);
CREATE TABLE Transacciones.OrdenInterbancaria (
    IdOrden bigint IDENTITY PRIMARY KEY,
    IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    IdAgencia char(3) NOT NULL REFERENCES Organizacion.Agencia(IdAgencia),
    IdCuentaOrigen int NOT NULL REFERENCES Cuentas.Cuenta(IdCuenta),
    IdInstitucion int NOT NULL REFERENCES Catalogo.InstitucionFinanciera(IdInstitucion),
    CuentaDestino varchar(40) NOT NULL,
    TipoCuentaDestino varchar(20) NOT NULL,
    TipoDocumentoBeneficiario varchar(20) NOT NULL,
    DocumentoBeneficiario varchar(40) NOT NULL,
    NombreBeneficiario nvarchar(150) NOT NULL,
    Concepto nvarchar(150) NOT NULL,
    Principal decimal(18,2) NOT NULL CHECK (Principal > 0),
    Comision decimal(18,2) NOT NULL DEFAULT 0 CHECK (Comision >= 0),
    Impuesto decimal(18,2) NOT NULL DEFAULT 0 CHECK (Impuesto >= 0),
    IdFechaContable int NOT NULL REFERENCES Contabilidad.FechaContable(IdFechaContable),
    IdTransaccionInicial bigint NOT NULL UNIQUE REFERENCES Transacciones.Transaccion(IdTransaccion),
    IdLote bigint NULL,
    SentidoLote char(1) NOT NULL DEFAULT 'S' CHECK (SentidoLote='S'),
    Estado varchar(12) NOT NULL CHECK (Estado IN ('Creada','Aprobada','Enviada','Confirmada','Rechazada','Cancelada')),
    Clave varchar(80) COLLATE Latin1_General_100_BIN2 NOT NULL,
    Huella binary(32) NOT NULL,
    CreadoPor varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    FechaCreacion datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME(),
    VersionNegocio int NOT NULL DEFAULT 1 CHECK (VersionNegocio > 0),
    CONSTRAINT FK_TIB_Orden_Lote FOREIGN KEY (IdLote, IdOrganizacion, IdAgencia, SentidoLote)
        REFERENCES Transacciones.LoteInterbancario(IdLote, IdOrganizacion, IdAgencia, Sentido),
    CONSTRAINT CK_TIB_Orden_Envio CHECK ((Estado NOT IN ('Enviada','Confirmada') OR IdLote IS NOT NULL)
        AND (IdLote IS NULL OR Estado IN ('Enviada','Confirmada','Rechazada'))),
    CONSTRAINT UQ_TIB_Orden_Clave UNIQUE (IdOrganizacion, IdAgencia, Clave),
    CONSTRAINT UQ_TIB_Orden_Alcance UNIQUE (IdOrden, IdOrganizacion, IdAgencia)
);
CREATE TABLE Transacciones.TransferenciaRecibida (
    IdRecibida bigint IDENTITY PRIMARY KEY,
    IdLote bigint NOT NULL,
    IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    IdAgencia char(3) NOT NULL,
    SentidoLote char(1) NOT NULL DEFAULT 'E' CHECK (SentidoLote='E'),
    NumeroLinea int NOT NULL CHECK (NumeroLinea > 0),
    RedReferencia varchar(30) COLLATE Latin1_General_100_BIN2 NOT NULL,
    Referencia varchar(80) COLLATE Latin1_General_100_BIN2 NOT NULL,
    CuentaDestino varchar(40) NOT NULL,
    IdCuenta int NULL REFERENCES Cuentas.Cuenta(IdCuenta),
    Ordenante nvarchar(150) NOT NULL,
    Monto decimal(18,2) NOT NULL CHECK (Monto > 0),
    Estado varchar(12) NOT NULL CHECK (Estado IN ('Pendiente','Aplicada','EnTransito','Asignada','Devuelta','Rechazada')),
    ReservaReferencia bit NOT NULL DEFAULT 0,
    Motivo varchar(60) NULL,
    VersionNegocio int NOT NULL DEFAULT 1 CHECK (VersionNegocio > 0),
    CONSTRAINT FK_TIB_Recibida_Lote FOREIGN KEY (IdLote, IdOrganizacion, IdAgencia, SentidoLote)
        REFERENCES Transacciones.LoteInterbancario(IdLote, IdOrganizacion, IdAgencia, Sentido),
    CONSTRAINT UQ_TIB_Recibida_Linea UNIQUE (IdLote, NumeroLinea),
    CONSTRAINT UQ_TIB_Recibida_Alcance UNIQUE (IdRecibida, IdOrganizacion, IdAgencia),
    CONSTRAINT CK_TIB_Recibida_Reserva CHECK (
        (Estado IN ('Aplicada','EnTransito','Asignada','Devuelta') AND ReservaReferencia=1)
        OR (Estado IN ('Pendiente','Rechazada') AND ReservaReferencia=0)),
    CONSTRAINT CK_TIB_Recibida_Cuenta CHECK (Estado NOT IN ('Aplicada','Asignada') OR IdCuenta IS NOT NULL)
);
CREATE UNIQUE INDEX UX_TIB_Recibida_Referencia ON Transacciones.TransferenciaRecibida
    (IdOrganizacion, RedReferencia, Referencia) WHERE ReservaReferencia=1;

CREATE TABLE Transacciones.InterbancariaEvento (
    IdEvento bigint IDENTITY PRIMARY KEY,
    IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    IdAgencia char(3) NOT NULL REFERENCES Organizacion.Agencia(IdAgencia),
    TipoObjetivo varchar(12) NOT NULL CHECK (TipoObjetivo IN ('ORDEN','LOTE','RECIBIDA','TRABAJO')),
    IdObjetivo bigint NOT NULL CHECK (IdObjetivo > 0),
    Evento varchar(60) NOT NULL,
    EstadoAnterior varchar(20) NULL,
    EstadoNuevo varchar(20) NULL,
    Actor varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    IdFechaContable int NULL REFERENCES Contabilidad.FechaContable(IdFechaContable),
    Correlacion uniqueidentifier NULL,
    CodigoMotivo varchar(60) NULL,
    FechaUtc datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME()
);
CREATE INDEX IX_TIB_Evento_Objetivo ON Transacciones.InterbancariaEvento
    (IdOrganizacion, IdAgencia, TipoObjetivo, IdObjetivo, IdEvento);
EXEC(N'CREATE TRIGGER Transacciones.trg_TIB_Evento_Inmutable ON Transacciones.InterbancariaEvento
AFTER UPDATE, DELETE AS BEGIN SET NOCOUNT ON; THROW 58212, N''El historial interbancario es inmutable.'', 1; END');

CREATE TABLE Transacciones.InterbancariaEfecto (
    IdEfecto bigint IDENTITY PRIMARY KEY,
    IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    IdAgencia char(3) NOT NULL,
    IdOrden bigint NULL,
    IdRecibida bigint NULL,
    Etapa varchar(16) NOT NULL,
    Hito varchar(10) NOT NULL,
    IdFechaContable int NOT NULL REFERENCES Contabilidad.FechaContable(IdFechaContable),
    IdTransaccion bigint NULL REFERENCES Transacciones.Transaccion(IdTransaccion),
    IdAsiento int NOT NULL UNIQUE REFERENCES Contabilidad.AsientoContable(IdAsientoContable),
    Correlacion uniqueidentifier NULL,
    FechaUtc datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT FK_TIB_Efecto_Orden FOREIGN KEY (IdOrden, IdOrganizacion, IdAgencia)
        REFERENCES Transacciones.OrdenInterbancaria(IdOrden, IdOrganizacion, IdAgencia),
    CONSTRAINT FK_TIB_Efecto_Recibida FOREIGN KEY (IdRecibida, IdOrganizacion, IdAgencia)
        REFERENCES Transacciones.TransferenciaRecibida(IdRecibida, IdOrganizacion, IdAgencia),
    CONSTRAINT CK_TIB_Efecto_Hito CHECK (
        (IdOrden IS NOT NULL AND IdRecibida IS NULL AND
            ((Etapa='Alta' AND Hito='I01') OR (Etapa='Cierre' AND Hito IN ('I02','I03'))))
        OR (IdOrden IS NULL AND IdRecibida IS NOT NULL AND
            ((Etapa='Ingreso' AND Hito IN ('I04','I05')) OR (Etapa='Resolucion' AND Hito IN ('I06A','I06D')))))
);
CREATE UNIQUE INDEX UX_TIB_Efecto_Orden ON Transacciones.InterbancariaEfecto (IdOrden, Etapa) WHERE IdOrden IS NOT NULL;
CREATE UNIQUE INDEX UX_TIB_Efecto_Recibida ON Transacciones.InterbancariaEfecto (IdRecibida, Etapa) WHERE IdRecibida IS NOT NULL;
EXEC(N'CREATE TRIGGER Transacciones.trg_TIB_Efecto_Inmutable ON Transacciones.InterbancariaEfecto
AFTER UPDATE, DELETE AS BEGIN SET NOCOUNT ON; THROW 58212, N''El efecto interbancario es inmutable.'', 1; END');

CREATE TABLE Transacciones.InterbancariaTrabajo (
    IdTrabajo bigint IDENTITY PRIMARY KEY,
    IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    IdAgencia char(3) NOT NULL REFERENCES Organizacion.Agencia(IdAgencia),
    Correlacion uniqueidentifier NOT NULL,
    Tipo varchar(12) NOT NULL CHECK (Tipo IN ('Publicar','Cancelar','Observar','Reintegrar')),
    Operacion varchar(20) COLLATE Latin1_General_100_BIN2 NOT NULL,
    TipoObjetivo varchar(40) NOT NULL,
    IdObjetivo varchar(60) NOT NULL,
    Actor varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    FechaNegocio date NOT NULL,
    Contenido nvarchar(max) NOT NULL CHECK (ISJSON(Contenido)=1),
    Huella binary(32) NOT NULL,
    Estado varchar(12) NOT NULL DEFAULT 'Pendiente'
        CHECK (Estado IN ('Pendiente','EnCurso','Revision','Hecho')),
    Obligacion bit NOT NULL,
    Intentos int NOT NULL DEFAULT 0 CHECK (Intentos >= 0),
    ProximaUtc datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME(),
    Token uniqueidentifier NULL,
    VenceUtc datetime2(7) NULL,
    IdSolicitud bigint NULL,
    Resultado varchar(16) NULL,
    CodigoError varchar(60) NULL,
    FechaCreacion datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME(),
    FechaActualizacion datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT UQ_TIB_Trabajo_Correlacion UNIQUE (IdOrganizacion, Correlacion, Tipo),
    CONSTRAINT CK_TIB_Trabajo_Toma CHECK (
        (Estado='EnCurso' AND Token IS NOT NULL AND VenceUtc IS NOT NULL)
        OR (Estado<>'EnCurso' AND Token IS NULL AND VenceUtc IS NULL)),
    CONSTRAINT CK_TIB_Trabajo_Reintegro CHECK (
        Tipo<>'Reintegrar' OR (Obligacion=1 AND IdSolicitud IS NULL))
);
CREATE INDEX IX_TIB_Trabajo_Proximo ON Transacciones.InterbancariaTrabajo (IdOrganizacion, Estado, ProximaUtc, IdTrabajo);

CREATE TABLE Transacciones.InterbancariaConfiguracion (
    IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    IdAgencia char(3) NOT NULL REFERENCES Organizacion.Agencia(IdAgencia),
    Hito varchar(10) NOT NULL CHECK (Hito IN ('I01','I02','I03','I04','I05','I06A','I06D')),
    VigenciaDesde date NOT NULL,
    CodigoTipo varchar(40) NOT NULL,
    CodigoCanal varchar(12) NOT NULL,
    CodigoPlantilla varchar(60) NOT NULL,
    CONSTRAINT PK_TIB_Configuracion PRIMARY KEY (IdOrganizacion, IdAgencia, Hito, VigenciaDesde)
);
COMMIT TRANSACTION;
