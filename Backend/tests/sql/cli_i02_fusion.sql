/* Lo que toca la unión de dos fichas (CLI-I02.3), como está en la base: columnas, reglas,
   enlaces y disparadores. Todo es propio de cada cooperativa salvo Catalogo. Lo usan
   test_cli_i02_union_enlaces_sql.py y test_cli_i02_fusion_sql.py. */
CREATE TABLE Catalogo.TipoRelacionCliente (
    Codigo varchar(20) NOT NULL CONSTRAINT PK_TipoRelacionCliente PRIMARY KEY,
    Nombre nvarchar(60) NOT NULL, UnaVigente bit NOT NULL, RequiereSoporte bit NOT NULL,
    Estado char(1) NOT NULL DEFAULT 'A'); -- NOSONAR: T-SQL, no PL/SQL
INSERT Catalogo.TipoRelacionCliente (Codigo, Nombre, UnaVigente, RequiereSoporte) VALUES
    ('Tutor', N'Tutor', 1, 1), ('RepresentanteLegal', N'Representante legal', 1, 1),
    ('Conyuge', N'Cónyuge', 0, 0), ('Firmante', N'Firmante', 0, 1), ('Referencia', N'Referencia', 0, 0);

CREATE TABLE Clientes.Cliente (
    IdCliente int IDENTITY(100,1) NOT NULL, @entidad@,
    Identificacion varchar(13) NOT NULL, TipoDocumento varchar(10) NOT NULL DEFAULT 'CED',
    TipoCliente varchar(10) NOT NULL DEFAULT 'Natural', RazonSocial varchar(250) NULL,
    NombreComercial varchar(250) NULL, IdActividadEconomica int NULL,
    Nombres varchar(250) NOT NULL, Apellidos varchar(250) NULL, FechaNacimiento date NULL,
    FechaConstitucion date NULL, Genero char(1) NULL,
    CodigoPaisNacionalidad char(3) NOT NULL DEFAULT 'ECU', EstadoCivil varchar(20) NULL,
    TelefonoConvencional varchar(15) NULL, TelefonoCelular varchar(15) NOT NULL DEFAULT '0000000000',
    Email varchar(150) NULL, ConsentimientoDatos bit NOT NULL DEFAULT 1,
    FechaConsentimiento datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    Estado varchar(10) NOT NULL DEFAULT 'Pendiente',
    FechaRegistro datetime2 NOT NULL DEFAULT SYSUTCDATETIME(), CreadoPor int NOT NULL DEFAULT 1,
    EmailVerificadoPor int NULL, FechaEmailVerificado datetime2(3) NULL,
    IdAgenciaRegistro char(3) NULL, MotivoEstado nvarchar(300) NULL,
    EmailRevision uniqueidentifier NOT NULL DEFAULT NEWID(),
    EmailPrincipalNormalizado AS (LOWER(LTRIM(RTRIM(Email))) COLLATE Latin1_General_100_BIN2) PERSISTED,
    CONSTRAINT PK_Cliente PRIMARY KEY (IdCliente, IdEntidad),
    CONSTRAINT CK_Cliente_Natural_FechaNacimiento
        CHECK (TipoCliente <> 'Natural' OR FechaNacimiento IS NOT NULL));
CREATE UNIQUE INDEX UX_Cliente_EmailPrincipal ON Clientes.Cliente(IdEntidad, EmailPrincipalNormalizado)
    WHERE Email IS NOT NULL AND Email <> '';

CREATE TABLE Clientes.ClientesHis (
    IdHistorial bigint IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL,
    TipoOperacion char(1) NOT NULL, CampoModificado varchar(100) NOT NULL, ModificadoPor int NOT NULL,
    DireccionIP varchar(45) NOT NULL, FechaModificacion datetime2 NOT NULL,
    Observaciones varchar(300) NULL, ValorAnterior varchar(500) NULL, ValorNuevo varchar(500) NULL,
    IdSolicitud bigint NULL, CONSTRAINT PK_ClientesHis PRIMARY KEY (IdHistorial, IdEntidad), @cliente@);

CREATE TABLE Clientes.ClienteArchivo (
    IdArchivo bigint IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL,
    ClaseDocumento varchar(30) NOT NULL, ClaveAlmacenamiento varchar(200) NOT NULL,
    NombreOriginal nvarchar(150) NOT NULL DEFAULT N'documento.pdf',
    TipoContenido varchar(50) NOT NULL DEFAULT 'application/pdf', TamanoBytes int NOT NULL DEFAULT 1000,
    HashSha256 binary(32) NOT NULL DEFAULT 0x00, EstadoAnalisis varchar(12) NOT NULL DEFAULT 'Pendiente',
    Version int NOT NULL DEFAULT 1, IdArchivoAnterior bigint NULL, Reemplazado bit NOT NULL DEFAULT 0,
    SubidoPor int NOT NULL DEFAULT 1, FechaSubida datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_ClienteArchivo PRIMARY KEY (IdArchivo, IdEntidad), @cliente@,
    CONSTRAINT UQ_ClienteArchivo_Clave UNIQUE (ClaveAlmacenamiento, IdEntidad),
    CONSTRAINT UQ_ClienteArchivo_TitularClase UNIQUE (IdArchivo, IdCliente, ClaseDocumento, IdEntidad),
    CONSTRAINT FK_ClienteArchivo_Anterior FOREIGN KEY (IdArchivoAnterior, IdCliente, ClaseDocumento, IdEntidad)
        REFERENCES Clientes.ClienteArchivo (IdArchivo, IdCliente, ClaseDocumento, IdEntidad));
CREATE UNIQUE INDEX UX_ClienteArchivo_Sucesor ON Clientes.ClienteArchivo(IdEntidad, IdArchivoAnterior)
    WHERE IdArchivoAnterior IS NOT NULL;

CREATE TABLE Clientes.ClienteDocumento (
    IdDocumento bigint IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL,
    TipoDocumento varchar(10) NOT NULL, Numero varchar(20) NOT NULL, CodigoPaisEmision char(3) NULL,
    FechaEmision date NULL, FechaVencimiento date NULL, Principal bit NOT NULL DEFAULT 0,
    Estado varchar(20) NOT NULL DEFAULT 'REGISTRADO', Version rowversion NOT NULL,
    CONSTRAINT PK_ClienteDocumento PRIMARY KEY (IdDocumento, IdEntidad), @cliente@);

CREATE TABLE Clientes.ClienteEmail (
    IdClienteEmail int IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL, Email varchar(150) NOT NULL,
    Etiqueta varchar(30) NOT NULL, Estado char(1) NOT NULL DEFAULT 'A', VerificadoPor int NULL,
    FechaVerificacion datetime2(3) NULL, CreadoPor int NOT NULL DEFAULT 1,
    FechaCreacion datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_ClienteEmail PRIMARY KEY (IdClienteEmail, IdEntidad), @cliente@,
    CONSTRAINT CK_ClienteEmail_Estado CHECK (Estado IN ('A', 'I')),
    CONSTRAINT CK_ClienteEmail_Minusculas CHECK (Email = LOWER(Email) COLLATE Latin1_General_CS_AS),
    CONSTRAINT CK_ClienteEmail_Verificado CHECK (VerificadoPor IS NULL AND FechaVerificacion IS NULL
        OR VerificadoPor IS NOT NULL AND FechaVerificacion IS NOT NULL));
CREATE UNIQUE INDEX UX_ClienteEmail_Activo ON Clientes.ClienteEmail(IdEntidad, IdCliente, Email)
    WHERE Estado = 'A';

CREATE TABLE Clientes.Direcciones (
    IdDireccion int IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL,
    TipoDireccion varchar(20) NOT NULL DEFAULT 'Domicilio', IdCiudad int NOT NULL DEFAULT 1,
    Sector varchar(100) NULL, CalleDireccion varchar(250) NOT NULL DEFAULT 'Calle',
    ReferenciaUbicacion varchar(250) NULL, CodigoPostal varchar(10) NULL,
    EsPrincipal bit NOT NULL DEFAULT 0, Estado varchar(10) NOT NULL DEFAULT 'Activo',
    CONSTRAINT PK_Direcciones PRIMARY KEY (IdDireccion, IdEntidad), @cliente@);
CREATE UNIQUE INDEX UX_Direcciones_Principal ON Clientes.Direcciones(IdEntidad, IdCliente)
    WHERE EsPrincipal = 1 AND Estado = 'Activo';

CREATE TABLE Clientes.ClienteRelacion (
    IdRelacion int IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL, IdClienteRelacionado int NOT NULL,
    TipoRelacion varchar(20) NOT NULL REFERENCES Catalogo.TipoRelacionCliente(Codigo),
    FechaInicio date NOT NULL, FechaFin date NULL, IdArchivoSoporte bigint NULL,
    CreadoPor int NOT NULL DEFAULT 1, FechaCreacion datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    AlcanceFirma varchar(20) NULL, TipoRespaldoAlta nvarchar(80) NULL, RespaldoAlta nvarchar(250) NULL,
    TipoRespaldoFin nvarchar(80) NULL, RespaldoFin nvarchar(250) NULL, FinalizadoPor int NULL,
    FinalizadoEn datetime2 NULL, IdArchivoSoporteFin bigint NULL,
    CONSTRAINT PK_ClienteRelacion PRIMARY KEY (IdRelacion, IdEntidad), @cliente@,
    CONSTRAINT FK_ClienteRelacion_Relacionado FOREIGN KEY (IdClienteRelacionado, IdEntidad)
        REFERENCES Clientes.Cliente (IdCliente, IdEntidad),
    CONSTRAINT CK_ClienteRelacion_Distintos CHECK (IdCliente <> IdClienteRelacionado),
    CONSTRAINT CK_ClienteRelacion_Fechas CHECK (FechaFin IS NULL OR FechaFin >= FechaInicio));
CREATE UNIQUE INDEX UX_ClienteRelacion_UnaVigente ON Clientes.ClienteRelacion(IdEntidad, IdCliente, TipoRelacion)
    WHERE FechaFin IS NULL AND TipoRelacion IN ('Tutor', 'RepresentanteLegal');

CREATE TABLE Clientes.ContactoTutor (
    IdContacto bigint IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL, IdRelacion int NOT NULL,
    EmailRevision uniqueidentifier NOT NULL DEFAULT NEWID(), ConfirmadoPor int NOT NULL DEFAULT 1,
    ConfirmadoEn datetime2 NOT NULL DEFAULT SYSUTCDATETIME(), FinalizadoEn datetime2 NULL,
    MotivoFin varchar(32) NULL,
    CONSTRAINT PK_ContactoTutor PRIMARY KEY (IdContacto, IdEntidad), @cliente@,
    CONSTRAINT FK_ContactoTutor_Relacion FOREIGN KEY (IdRelacion, IdEntidad)
        REFERENCES Clientes.ClienteRelacion (IdRelacion, IdEntidad));
CREATE UNIQUE INDEX UX_ContactoTutor_Vigente ON Clientes.ContactoTutor(IdEntidad, IdCliente)
    WHERE FinalizadoEn IS NULL;

CREATE TABLE Clientes.RepresentacionEmpresarial (
    IdVersion int IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL, FechaInicio date NOT NULL,
    FechaFin date NULL, MinimoFirmantes int NOT NULL DEFAULT 1, RegistradoPor int NOT NULL DEFAULT 1,
    FechaRegistro datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_RepresentacionEmpresarial PRIMARY KEY (IdVersion, IdEntidad), @cliente@,
    CONSTRAINT CK_RepresentacionEmpresarial_Fechas CHECK (FechaFin IS NULL OR FechaFin >= FechaInicio),
    CONSTRAINT UQ_RepresentacionEmpresarial_Fecha UNIQUE (IdCliente, FechaInicio, IdEntidad));
CREATE UNIQUE INDEX UX_RepresentacionEmpresarial_Vigente
    ON Clientes.RepresentacionEmpresarial(IdEntidad, IdCliente) WHERE FechaFin IS NULL;
CREATE TABLE Clientes.RepresentanteEmpresarial (
    IdVersion int NOT NULL, IdRepresentante int NOT NULL, @entidad@,
    Cargo nvarchar(80) NOT NULL DEFAULT N'Gerente', Obligatorio bit NOT NULL DEFAULT 0,
    FechaNombramiento date NOT NULL DEFAULT '20250101', FinPeriodo date NULL,
    TipoRespaldo nvarchar(80) NOT NULL DEFAULT N'Nombramiento', Respaldo nvarchar(250) NOT NULL DEFAULT N'N-1',
    TipoRespaldoContinuidad nvarchar(80) NULL, RespaldoContinuidad nvarchar(250) NULL,
    IdArchivoSoporte bigint NULL, IdArchivoContinuidad bigint NULL,
    CONSTRAINT PK_RepresentanteEmpresarial PRIMARY KEY (IdVersion, IdRepresentante, IdEntidad),
    CONSTRAINT FK_RepresentanteEmpresarial_Version FOREIGN KEY (IdVersion, IdEntidad)
        REFERENCES Clientes.RepresentacionEmpresarial (IdVersion, IdEntidad),
    CONSTRAINT FK_RepresentanteEmpresarial_Cliente FOREIGN KEY (IdRepresentante, IdEntidad)
        REFERENCES Clientes.Cliente (IdCliente, IdEntidad));
CREATE TABLE Clientes.ConsentimientoEmpresarial (
    IdVersion int NOT NULL, IdFirmante int NOT NULL, @entidad@, VersionTexto nvarchar(80) NOT NULL DEFAULT N'v1',
    FechaFirma date NOT NULL DEFAULT '20250101', TipoRespaldo nvarchar(80) NOT NULL DEFAULT N'Acta',
    Respaldo nvarchar(250) NOT NULL DEFAULT N'A-1', VerificadoPor int NOT NULL DEFAULT 1,
    FechaVerificacion datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_ConsentimientoEmpresarial PRIMARY KEY (IdVersion, IdFirmante, IdEntidad),
    CONSTRAINT FK_ConsentimientoEmpresarial_Firmante FOREIGN KEY (IdVersion, IdFirmante, IdEntidad)
        REFERENCES Clientes.RepresentanteEmpresarial (IdVersion, IdRepresentante, IdEntidad));

CREATE TABLE Clientes.RiesgoCliente (
    IdEvaluacion int IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL, NivelRiesgoLAFT varchar(10) NOT NULL,
    EsPEP bit NOT NULL DEFAULT 0, ResultadoEvaluacion varchar(10) NOT NULL DEFAULT 'Aprobado',
    FechaEvaluacion datetime2 NOT NULL DEFAULT SYSUTCDATETIME(), Evaluador int NOT NULL DEFAULT 1,
    Observaciones varchar(250) NULL, TieneAntecedentes bit NOT NULL DEFAULT 0, IdTipoAntecedente int NULL,
    EsVigente bit NOT NULL DEFAULT 0, VigenteHasta date NULL, IdSolicitud bigint NULL,
    CONSTRAINT PK_RiesgoCliente PRIMARY KEY (IdEvaluacion, IdEntidad), @cliente@);
CREATE UNIQUE INDEX UX_RiesgoCliente_Vigente ON Clientes.RiesgoCliente(IdEntidad, IdCliente) WHERE EsVigente = 1;
CREATE TABLE Clientes.RiesgoClienteAntecedente (
    IdEvaluacion int NOT NULL, IdTipoAntecedente int NOT NULL, @entidad@,
    CONSTRAINT PK_RiesgoClienteAntecedente PRIMARY KEY (IdEvaluacion, IdTipoAntecedente, IdEntidad),
    CONSTRAINT FK_RiesgoClienteAntecedente_Evaluacion FOREIGN KEY (IdEvaluacion, IdEntidad)
        REFERENCES Clientes.RiesgoCliente (IdEvaluacion, IdEntidad));
CREATE TABLE Clientes.RiesgoReevaluacion (
    IdApertura int IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL, Motivo nvarchar(300) NOT NULL,
    SolicitadoPor int NOT NULL, IdSolicitud bigint NOT NULL,
    FechaApertura datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_RiesgoReevaluacion PRIMARY KEY (IdApertura, IdEntidad), @cliente@,
    CONSTRAINT UQ_RiesgoReevaluacion_Solicitud UNIQUE (IdSolicitud, IdEntidad));
CREATE TABLE Clientes.RiesgoEvaluacionIntento (
    IdIntento int IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL, IdApertura int NULL,
    Evaluador int NOT NULL, FechaIntento datetime2 NOT NULL DEFAULT SYSUTCDATETIME(), IdEvaluacion int NULL,
    IdSolicitud bigint NULL, CONSTRAINT PK_RiesgoEvaluacionIntento PRIMARY KEY (IdIntento, IdEntidad), @cliente@);

CREATE TABLE Clientes.SeguimientoTarea (
    Evento varchar(40) NOT NULL, IdReferencia bigint NOT NULL, FechaHito date NOT NULL, @entidad@,
    IdCliente int NOT NULL, FechaRegistro datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_SeguimientoTarea PRIMARY KEY (Evento, IdReferencia, FechaHito, IdEntidad), @cliente@);
CREATE TABLE Clientes.TramiteAlta (
    IdTramite uniqueidentifier NOT NULL DEFAULT NEWID(), @entidad@, IdAsesor int NOT NULL DEFAULT 1,
    IdCliente int NULL, CONSTRAINT PK_TramiteAlta PRIMARY KEY (IdTramite, IdEntidad), @cliente@);
CREATE TABLE Caja.AtencionSocio (
    IdAtencion uniqueidentifier NOT NULL DEFAULT NEWID(), @entidad@, IdJornadaCaja int NOT NULL DEFAULT 1,
    IdCliente int NOT NULL, CONSTRAINT PK_AtencionSocio PRIMARY KEY (IdEntidad, IdAtencion), @cliente@);

CREATE TABLE Cuentas.Cuenta (
    IdCuenta int IDENTITY(1000,1) NOT NULL, @entidad@, NumeroCuenta varchar(20) NOT NULL, IdCliente int NOT NULL,
    IdAgencia char(3) NOT NULL DEFAULT '001', IdProducto int NOT NULL DEFAULT 1,
    Saldo decimal(18,2) NOT NULL DEFAULT 0, SaldoRetenido decimal(18,2) NOT NULL DEFAULT 0,
    Estado varchar(10) NOT NULL DEFAULT 'Activa', FechaApertura date NOT NULL DEFAULT '20260101',
    FechaCierre date NULL, CreadoPor int NOT NULL DEFAULT 1, IdSubProducto int NULL,
    CONSTRAINT PK_Cuenta PRIMARY KEY (IdCuenta, IdEntidad), @cliente@,
    CONSTRAINT UQ_Cuenta_Cuenta_Cliente UNIQUE (IdEntidad, IdCuenta, IdCliente));
CREATE TABLE Cuentas.CuentaAutorizado (
    IdCuentaAutorizado int IDENTITY NOT NULL, @entidad@, IdCuenta int NOT NULL, IdClienteAutorizado int NOT NULL,
    Rol varchar(20) NOT NULL, IdClienteRelacion int NULL, FechaInicio date NOT NULL DEFAULT '20260101',
    FechaFin date NULL, CreadoPor int NOT NULL DEFAULT 1, RevocadoEn datetime2 NULL, IdVersionRepresentacion int NULL,
    CONSTRAINT PK_CuentaAutorizado PRIMARY KEY (IdCuentaAutorizado, IdEntidad),
    CONSTRAINT FK_CuentaAutorizado_Cuenta FOREIGN KEY (IdCuenta, IdEntidad) REFERENCES Cuentas.Cuenta (IdCuenta, IdEntidad),
    CONSTRAINT FK_CuentaAutorizado_Cliente FOREIGN KEY (IdClienteAutorizado, IdEntidad)
        REFERENCES Clientes.Cliente (IdCliente, IdEntidad),
    CONSTRAINT FK_CuentaAutorizado_Relacion FOREIGN KEY (IdClienteRelacion, IdEntidad)
        REFERENCES Clientes.ClienteRelacion (IdRelacion, IdEntidad),
    CONSTRAINT FK_CuentaAutorizado_Representacion FOREIGN KEY (IdVersionRepresentacion, IdClienteAutorizado, IdEntidad)
        REFERENCES Clientes.RepresentanteEmpresarial (IdVersion, IdRepresentante, IdEntidad),
    CONSTRAINT CK_CuentaAutorizado_Rol CHECK (Rol IN ('Tutor', 'RepresentanteLegal', 'Firmante')),
    CONSTRAINT CK_CuentaAutorizado_Fechas CHECK (FechaFin IS NULL OR FechaFin >= FechaInicio));
CREATE UNIQUE INDEX UX_CuentaAutorizado_Vigente
    ON Cuentas.CuentaAutorizado(IdEntidad, IdCuenta, IdClienteAutorizado, Rol) WHERE FechaFin IS NULL;

CREATE TABLE Tarjeta.Tarjeta (
    IdTarjeta int IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL, IdCuenta int NOT NULL,
    IdSubProducto int NULL, Estado varchar(20) NOT NULL DEFAULT 'Activa',
    CONSTRAINT PK_Tarjeta PRIMARY KEY (IdTarjeta, IdEntidad), @cliente@,
    CONSTRAINT FK_Tarjeta_CuentaCliente FOREIGN KEY (IdEntidad, IdCuenta, IdCliente)
        REFERENCES Cuentas.Cuenta (IdEntidad, IdCuenta, IdCliente));
CREATE TABLE Tarjeta.EnviosTarjeta (
    IdEnvio int IDENTITY NOT NULL, @entidad@, IdTarjeta int NOT NULL, IdCliente int NOT NULL,
    CONSTRAINT PK_EnviosTarjeta PRIMARY KEY (IdEnvio, IdEntidad), @cliente@,
    CONSTRAINT FK_EnviosTarjeta_Tarjeta FOREIGN KEY (IdTarjeta, IdEntidad) REFERENCES Tarjeta.Tarjeta (IdTarjeta, IdEntidad));

CREATE TABLE Transacciones.Transaccion (
    IdTransaccion bigint IDENTITY NOT NULL, @entidad@, IdCuenta int NOT NULL, TipoTransaccion varchar(30) NOT NULL,
    Monto decimal(18,2) NOT NULL, CONSTRAINT PK_Transaccion PRIMARY KEY (IdTransaccion, IdEntidad),
    CONSTRAINT FK_Transaccion_Cuenta FOREIGN KEY (IdCuenta, IdEntidad) REFERENCES Cuentas.Cuenta (IdCuenta, IdEntidad));
CREATE TABLE Transacciones.TransaccionPersona (
    IdTransaccion bigint NOT NULL, @entidad@, Rol varchar(12) NOT NULL, IdCliente int NULL,
    CodigoTipoDocumento varchar(10) NULL, NumeroDocumento varchar(20) NULL, Nombre nvarchar(150) NULL,
    DocumentoVerificado bit NOT NULL DEFAULT 1, DeclaraOrigenFondos nvarchar(250) NULL,
    CONSTRAINT PK_TransaccionPersona PRIMARY KEY (IdTransaccion, IdEntidad), @cliente@,
    CONSTRAINT CK_TransaccionPersona_Cliente CHECK (Rol = 'Tercero' AND IdCliente IS NULL
        AND NumeroDocumento IS NOT NULL OR Rol <> 'Tercero' AND IdCliente IS NOT NULL AND NumeroDocumento IS NULL));
CREATE TABLE Transacciones.OperacionInusual (
    IdOperacion bigint IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL, IdCuenta int NOT NULL,
    Monto decimal(18,2) NOT NULL DEFAULT 1, IdSolicitud bigint NULL, Estado varchar(10) NOT NULL DEFAULT 'Pendiente',
    CONSTRAINT PK_OperacionInusual PRIMARY KEY (IdEntidad, IdOperacion), @cliente@);
CREATE TABLE Parametros.LimiteOperacion (
    IdLimiteOperacion int IDENTITY NOT NULL, @entidad@, CodigoTipoTransaccion varchar(30) NOT NULL, IdCanal int NULL,
    GrupoID int NULL, IdAgencia char(3) NULL, MontoRequiereAprobacion decimal(18,2) NULL,
    MontoMaximoOperacion decimal(18,2) NULL, MontoMaximoDiario decimal(18,2) NULL, VigenciaDesde date NOT NULL,
    VigenciaHasta date NULL, Estado char(1) NOT NULL DEFAULT 'A', IdSolicitud bigint NULL,
    CreadoPor int NOT NULL DEFAULT 1, FechaCreacion datetime2 NOT NULL DEFAULT SYSUTCDATETIME(), IdClienteLimite int NULL,
    CONSTRAINT PK_LimiteOperacion PRIMARY KEY (IdLimiteOperacion, IdEntidad),
    CONSTRAINT FK_LimiteOperacion_Cliente FOREIGN KEY (IdClienteLimite, IdEntidad)
        REFERENCES Clientes.Cliente (IdCliente, IdEntidad),
    CONSTRAINT CK_LimiteOperacion_Estado CHECK (Estado IN ('A', 'C')),
    CONSTRAINT CK_LimiteOperacion_Vigencia CHECK (VigenciaHasta IS NULL OR VigenciaHasta >= VigenciaDesde));
CREATE UNIQUE INDEX UX_LimiteOperacion_Compartido
    ON Parametros.LimiteOperacion(IdEntidad, CodigoTipoTransaccion, IdClienteLimite, VigenciaDesde)
    WHERE Estado = 'A' AND IdCanal IS NULL;

CREATE TABLE Credito.ParametroPolitica (
    IdParametro int IDENTITY NOT NULL, @entidad@, Clave varchar(40) NOT NULL, Valor decimal(18,6) NOT NULL,
    Estado varchar(10) NOT NULL DEFAULT 'Activo', VigenciaDesde date NOT NULL, VigenciaHasta date NULL,
    CONSTRAINT PK_ParametroPolitica PRIMARY KEY (IdParametro, IdEntidad));
CREATE TABLE Credito.Garante (
    IdGarante int IDENTITY NOT NULL, @entidad@, IdCliente int NULL, Identificacion varchar(13) NOT NULL,
    Nombres nvarchar(150) NULL, Apellidos nvarchar(150) NULL, TelefonoCelular varchar(20) NULL,
    Email varchar(150) NULL, IngresoMensual decimal(18,2) NULL, EsExterno bit NOT NULL,
    CodigoTipoDocumento varchar(20) NULL, FechaNacimiento date NULL, FechaConsentimiento datetime2(7) NULL,
    IdAgenciaRegistro char(3) NULL, CONSTRAINT PK_Garante PRIMARY KEY (IdGarante, IdEntidad), @cliente@,
    CONSTRAINT UQ_Garante_Identificacion UNIQUE (Identificacion, IdEntidad),
    CONSTRAINT CK_Garante_Origen CHECK (EsExterno = 0 AND IdCliente IS NOT NULL
        OR EsExterno = 1 AND IdCliente IS NULL));
CREATE TABLE Credito.SituacionFinanciera (
    IdSituacion bigint IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL, IdPeticion uniqueidentifier NULL,
    EsVigente bit NOT NULL DEFAULT 1, FechaDeclaracion date NOT NULL DEFAULT '20260101',
    VigenteHasta date NOT NULL DEFAULT '20271231', RegistradoPor int NOT NULL DEFAULT 1,
    CONSTRAINT PK_SituacionFinanciera PRIMARY KEY (IdSituacion, IdEntidad), @cliente@,
    CONSTRAINT UQ_SituacionFinanciera_Cliente UNIQUE (IdSituacion, IdCliente, IdEntidad));
CREATE UNIQUE INDEX UX_SituacionFinanciera_Vigente ON Credito.SituacionFinanciera(IdEntidad, IdCliente)
    WHERE EsVigente = 1;
CREATE UNIQUE INDEX UX_SituacionFinanciera_Peticion ON Credito.SituacionFinanciera(IdEntidad, IdCliente, IdPeticion)
    WHERE IdPeticion IS NOT NULL;
CREATE TABLE Credito.ReporteBuro (
    IdReporte bigint IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL, Score smallint NOT NULL DEFAULT 700,
    FechaConsulta datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_ReporteBuro PRIMARY KEY (IdReporte, IdEntidad), @cliente@,
    CONSTRAINT UQ_ReporteBuro_Cliente UNIQUE (IdReporte, IdCliente, IdEntidad));
CREATE TABLE Credito.CreditoSolicitud (
    IdSolicitud bigint IDENTITY NOT NULL, @entidad@, NumeroSolicitud varchar(20) NULL, IdCliente int NOT NULL,
    IdTipoCredito int NOT NULL DEFAULT 1, IdSituacion bigint NOT NULL, IdReporteBuro bigint NULL,
    Monto decimal(18,2) NOT NULL DEFAULT 1000, Estado varchar(20) NOT NULL DEFAULT 'REGISTRADA',
    FechaResolucion datetime2 NULL, IdGarante int NULL, IdSubProducto int NULL,
    CONSTRAINT PK_CreditoSolicitud PRIMARY KEY (IdSolicitud, IdEntidad), @cliente@,
    CONSTRAINT UQ_CreditoSolicitud_Cliente UNIQUE (IdSolicitud, IdCliente, IdTipoCredito, IdEntidad),
    CONSTRAINT FK_CreditoSolicitud_Garante FOREIGN KEY (IdGarante, IdEntidad) REFERENCES Credito.Garante (IdGarante, IdEntidad),
    CONSTRAINT FK_CreditoSolicitud_SituacionCliente FOREIGN KEY (IdSituacion, IdCliente, IdEntidad)
        REFERENCES Credito.SituacionFinanciera (IdSituacion, IdCliente, IdEntidad),
    CONSTRAINT FK_CreditoSolicitud_BuroCliente FOREIGN KEY (IdReporteBuro, IdCliente, IdEntidad)
        REFERENCES Credito.ReporteBuro (IdReporte, IdCliente, IdEntidad));
CREATE UNIQUE INDEX UX_Solicitud_UnaAbierta ON Credito.CreditoSolicitud(IdEntidad, IdCliente, IdSubProducto)
    WHERE Estado IN ('REGISTRADA', 'REVISION_MANUAL', 'APROBADA');
CREATE TABLE Credito.CreditoGarante (
    IdSolicitud bigint NOT NULL, IdGarante int NOT NULL, @entidad@, Estado varchar(10) NOT NULL DEFAULT 'Activo',
    CONSTRAINT PK_CreditoGarante PRIMARY KEY (IdSolicitud, IdGarante, IdEntidad),
    CONSTRAINT FK_CreditoGarante_Solicitud FOREIGN KEY (IdSolicitud, IdEntidad)
        REFERENCES Credito.CreditoSolicitud (IdSolicitud, IdEntidad),
    CONSTRAINT FK_CreditoGarante_Garante FOREIGN KEY (IdGarante, IdEntidad) REFERENCES Credito.Garante (IdGarante, IdEntidad));
CREATE TABLE Credito.CreditoDesembolso (
    IdDesembolso bigint IDENTITY NOT NULL, @entidad@, NumeroDesembolso varchar(30) NULL, IdCliente int NOT NULL,
    IdTipoCredito int NOT NULL DEFAULT 1, IdCuentaDesembolso int NOT NULL, MontoDesembolsado decimal(18,2) NOT NULL DEFAULT 1000,
    Estado varchar(15) NOT NULL DEFAULT 'PENDIENTE', FechaDesembolso datetime2 NULL,
    FechaHoraSistema datetime2 NOT NULL DEFAULT SYSUTCDATETIME(), IdTransaccionDesembolso bigint NULL, IdSolicitud bigint NOT NULL,
    CONSTRAINT PK_CreditoDesembolso PRIMARY KEY (IdDesembolso, IdEntidad), @cliente@,
    CONSTRAINT FK_CreditoDesembolso_CuentaCliente FOREIGN KEY (IdEntidad, IdCuentaDesembolso, IdCliente)
        REFERENCES Cuentas.Cuenta (IdEntidad, IdCuenta, IdCliente),
    CONSTRAINT FK_CreditoDesembolso_Solicitud FOREIGN KEY (IdSolicitud, IdCliente, IdTipoCredito, IdEntidad)
        REFERENCES Credito.CreditoSolicitud (IdSolicitud, IdCliente, IdTipoCredito, IdEntidad));
CREATE TABLE Credito.Credito (
    IdCredito bigint IDENTITY NOT NULL, @entidad@, NumeroCredito varchar(20) NOT NULL, IdSolicitud bigint NOT NULL,
    IdCliente int NOT NULL, IdCuentaDesembolso int NOT NULL, Estado varchar(15) NOT NULL DEFAULT 'Vigente',
    CONSTRAINT PK_Credito PRIMARY KEY (IdCredito, IdEntidad), @cliente@,
    CONSTRAINT UQ_Credito_Solicitud UNIQUE (IdSolicitud, IdEntidad),
    CONSTRAINT FK_Credito_Solicitud FOREIGN KEY (IdSolicitud, IdEntidad) REFERENCES Credito.CreditoSolicitud (IdSolicitud, IdEntidad));

CREATE TABLE Notificaciones.Envio (
    IdEnvio bigint IDENTITY NOT NULL, @entidad@, IdCliente int NOT NULL,
    CONSTRAINT PK_Envio PRIMARY KEY (IdEntidad, IdEnvio), @cliente@);
CREATE TABLE Notificaciones.PreferenciaAviso (
    @entidad@, IdCliente int NOT NULL, Canal varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL,
    Activo bit NOT NULL, ActualizadoPor int NOT NULL DEFAULT 1,
    CONSTRAINT PK_PreferenciaAviso PRIMARY KEY (IdEntidad, IdCliente, Canal), @cliente@);
CREATE TABLE Notificaciones.Suscripcion (
    @entidad@, IdSuscripcion bigint IDENTITY NOT NULL, IdCliente int NOT NULL,
    TipoEnvio varchar(12) COLLATE Latin1_General_100_BIN2 NOT NULL,
    Accion varchar(12) COLLATE Latin1_General_100_BIN2 NOT NULL,
    Medio varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL,
    Referencia nvarchar(100) NULL, VersionTexto nvarchar(80) NULL,
    Otorgante varchar(13) COLLATE Latin1_General_100_BIN2 NULL, RegistradoPor int NOT NULL,
    CONSTRAINT PK_Suscripcion PRIMARY KEY (IdEntidad, IdSuscripcion), @cliente@,
    CONSTRAINT CK_Suscripcion_Autorizacion CHECK (
        TipoEnvio <> 'COMERCIAL' OR Accion NOT IN ('ALTA','CONFIRMACION')
        OR (Referencia IS NOT NULL AND VersionTexto IS NOT NULL AND Otorgante IS NOT NULL)));

CREATE TABLE Organizacion.MiembroGobierno (
    @entidad@, IdMiembro int IDENTITY NOT NULL, IdOrgano int NOT NULL, IdCliente int NOT NULL,
    Cargo varchar(20) NOT NULL, FechaCese date NULL, FechaAnulacionUTC datetime2(0) NULL,
    CONSTRAINT PK_MiembroGobierno PRIMARY KEY (IdEntidad, IdMiembro), @cliente@);
CREATE TABLE Organizacion.DignidadGobierno (
    @entidad@, IdDignidad int IDENTITY NOT NULL, IdOrgano int NOT NULL, IdCliente int NOT NULL,
    IdMiembro int NULL, Dignidad varchar(15) NOT NULL, Hasta date NULL, FechaAnulacionUTC datetime2(0) NULL,
    CONSTRAINT PK_DignidadGobierno PRIMARY KEY (IdEntidad, IdDignidad), @cliente@,
    CONSTRAINT FK_DignidadGobierno_Miembro FOREIGN KEY (IdEntidad, IdMiembro)
        REFERENCES Organizacion.MiembroGobierno (IdEntidad, IdMiembro));

CREATE TABLE Sistema.Absorcion (
    @entidad@, IdAbsorcion int IDENTITY NOT NULL, Estado varchar(12) NOT NULL DEFAULT 'CONFIRMADA',
    CONSTRAINT PK_Absorcion PRIMARY KEY (IdEntidad, IdAbsorcion));
CREATE TABLE Sistema.AbsorcionNumero (
    @entidad@, IdAbsorcion int NOT NULL, CodigoOrigen varchar(20) COLLATE Latin1_General_100_BIN2 NOT NULL,
    Tipo varchar(7) NOT NULL, NumeroAnterior varchar(40) COLLATE Latin1_General_100_BIN2 NOT NULL,
    IdCliente int NOT NULL, IdCuenta int NULL,
    CONSTRAINT PK_AbsorcionNumero PRIMARY KEY (IdEntidad, CodigoOrigen, Tipo, NumeroAnterior), @cliente@,
    CONSTRAINT FK_AbsorcionNumero_Absorcion FOREIGN KEY (IdEntidad, IdAbsorcion)
        REFERENCES Sistema.Absorcion (IdEntidad, IdAbsorcion),
    CONSTRAINT FK_AbsorcionNumero_Cuenta FOREIGN KEY (IdEntidad, IdCuenta, IdCliente)
        REFERENCES Cuentas.Cuenta (IdEntidad, IdCuenta, IdCliente),
    CONSTRAINT CK_AbsorcionNumero_Tipo CHECK (
        (Tipo = 'CLIENTE' AND IdCuenta IS NULL) OR (Tipo = 'CUENTA' AND IdCuenta IS NOT NULL)));
GO
CREATE TRIGGER Notificaciones.trg_Suscripcion_Inmutable
ON Notificaciones.Suscripcion
AFTER UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM deleted)
        THROW 59101, 'Las altas y bajas de envios no se modifican ni se eliminan.', 1;
END;
GO
CREATE TRIGGER Clientes.TR_Cliente_EmailRevision ON Clientes.Cliente AFTER UPDATE AS
BEGIN
    SET NOCOUNT ON;
    IF NOT UPDATE(Email) RETURN;
    DECLARE @cambiados TABLE (IdCliente int PRIMARY KEY);
    INSERT @cambiados
    SELECT i.IdCliente FROM inserted i JOIN deleted d ON d.IdCliente=i.IdCliente
    WHERE ISNULL(i.Email, '') COLLATE Latin1_General_100_BIN2 <>
          ISNULL(d.Email, '') COLLATE Latin1_General_100_BIN2;
    UPDATE c SET EmailRevision=NEWID()
    FROM Clientes.Cliente c JOIN @cambiados x ON x.IdCliente=c.IdCliente;
    UPDATE ct SET FinalizadoEn=SYSUTCDATETIME(), MotivoFin='CORREO_CAMBIO'
    FROM Clientes.ContactoTutor ct
    JOIN Clientes.ClienteRelacion r ON r.IdRelacion=ct.IdRelacion
    WHERE ct.FinalizadoEn IS NULL AND EXISTS (
        SELECT 1 FROM @cambiados x WHERE x.IdCliente IN (ct.IdCliente,r.IdClienteRelacionado)
    );
END;
GO
CREATE   TRIGGER Clientes.trg_ClientesHis_Inmutable
            ON Clientes.ClientesHis
            INSTEAD OF UPDATE, DELETE
            AS
            /* T-06: registro histórico. Las correcciones se hacen con un movimiento nuevo (reverso o ajuste). */
            BEGIN
                SET NOCOUNT ON;
                IF EXISTS (SELECT 1 FROM deleted)
                    THROW 57001, N'Esta tabla es histórica: no se modifica ni se elimina. Registre un reverso o un ajuste.', 1;
            END;
GO

CREATE   TRIGGER Clientes.trg_RiesgoCliente_Evaluacion
ON Clientes.RiesgoCliente
AFTER INSERT
AS
/* Insertar las evaluaciones con EsVigente = 0: este trigger marca como vigente la más
   reciente de cada cliente y bloquea al cliente si resulta Rechazado. El paso de
   Pendiente a Activo lo decide el backend (E5-06, cliente_habilitado). */
BEGIN
    SET NOCOUNT ON;
    IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;

    UPDATE r
    SET EsVigente = CASE WHEN r.IdEvaluacion = u.IdUltima THEN 1 ELSE 0 END
    FROM Clientes.RiesgoCliente r
    JOIN (SELECT c.IdCliente,
                 (SELECT TOP (1) x.IdEvaluacion FROM Clientes.RiesgoCliente x
                  WHERE x.IdCliente = c.IdCliente
                  ORDER BY x.FechaEvaluacion DESC, x.IdEvaluacion DESC) AS IdUltima
          FROM (SELECT DISTINCT IdCliente FROM inserted) c) u ON u.IdCliente = r.IdCliente
    WHERE r.EsVigente <> CASE WHEN r.IdEvaluacion = u.IdUltima THEN 1 ELSE 0 END;

    UPDATE cl
    SET Estado = 'Bloqueado'
    FROM Clientes.Cliente cl
    JOIN Clientes.RiesgoCliente r ON r.IdCliente = cl.IdCliente AND r.EsVigente = 1
    WHERE cl.IdCliente IN (SELECT IdCliente FROM inserted)
      AND r.ResultadoEvaluacion = 'Rechazado'
      AND cl.Estado <> 'Bloqueado';
END;
GO
CREATE   TRIGGER Credito.trg_CreditoDesembolso_Reglas
        ON Credito.CreditoDesembolso
        AFTER INSERT, UPDATE
        AS
        BEGIN
            SET NOCOUNT ON;
            /* CR-01: solicitud APROBADA y aprobación vigente (parámetro VIGENCIA_APROBACION, en días) */
            IF EXISTS (SELECT 1 FROM inserted d JOIN Credito.CreditoSolicitud s ON s.IdSolicitud = d.IdSolicitud
                       WHERE d.Estado <> 'REVERSADO' AND s.Estado <> 'APROBADA')
                THROW 55005, N'Solo se puede desembolsar una solicitud en estado APROBADA.', 1;
            IF EXISTS (SELECT 1 FROM inserted d
                       JOIN Credito.CreditoSolicitud s ON s.IdSolicitud = d.IdSolicitud
                       CROSS APPLY (SELECT TOP (1) p.Valor FROM Credito.ParametroPolitica p
                                    WHERE p.Clave = 'VIGENCIA_APROBACION' AND p.Estado = 'Activo'
                                      AND p.VigenciaDesde <= CAST(s.FechaResolucion AS date)
                                      AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta > CAST(s.FechaResolucion AS date))
                                    ORDER BY p.VigenciaDesde DESC) vig
                       WHERE d.Estado = 'DESEMBOLSADO'
                         AND DATEDIFF(day, s.FechaResolucion, COALESCE(d.FechaDesembolso, d.FechaHoraSistema)) > vig.Valor)
                THROW 55006, N'La aprobación de la solicitud venció (VIGENCIA_APROBACION): vuelva a evaluarla.', 1;
            /* CR-02: la suma de desembolsos no reversados no supera el monto aprobado */
            IF EXISTS (SELECT 1 FROM Credito.CreditoSolicitud s
                       WHERE s.IdSolicitud IN (SELECT IdSolicitud FROM inserted)
                         AND s.Monto < (SELECT SUM(d.MontoDesembolsado) FROM Credito.CreditoDesembolso d
                                        WHERE d.IdSolicitud = s.IdSolicitud AND d.Estado <> 'REVERSADO'))
                THROW 55007, N'Los desembolsos superan el monto aprobado de la solicitud.', 1;
            /* CR-16: la transacción es un desembolso de la cuenta indicada y no supera el monto */
            IF EXISTS (SELECT 1 FROM inserted d JOIN Transacciones.Transaccion t ON t.IdTransaccion = d.IdTransaccionDesembolso
                       WHERE t.IdCuenta <> d.IdCuentaDesembolso OR t.TipoTransaccion <> 'Desembolso_Credito'
                          OR t.Monto > d.MontoDesembolsado)
                THROW 55008, N'La transacción del desembolso no corresponde a la cuenta, al tipo o al monto del desembolso.', 1;
        END;
GO
CREATE   TRIGGER Credito.trg_CreditoGarante_NoDeudor
        ON Credito.CreditoGarante
        AFTER INSERT, UPDATE
        AS
        BEGIN
            SET NOCOUNT ON;
            IF EXISTS (SELECT 1 FROM inserted i
                       JOIN Credito.CreditoSolicitud s ON s.IdSolicitud = i.IdSolicitud
                       JOIN Clientes.Cliente c ON c.IdCliente = s.IdCliente
                       JOIN Credito.Garante g ON g.IdGarante = i.IdGarante
                       WHERE g.IdCliente = s.IdCliente OR g.Identificacion = c.Identificacion)
                THROW 55001, N'El garante no puede ser el mismo cliente que solicita el crédito.', 1;
        END;
GO
CREATE   TRIGGER Credito.trg_CreditoSolicitud_GaranteNoDeudor
        ON Credito.CreditoSolicitud
        AFTER INSERT, UPDATE
        AS
        BEGIN
            SET NOCOUNT ON;
            IF EXISTS (SELECT 1 FROM inserted s
                       JOIN Clientes.Cliente c ON c.IdCliente = s.IdCliente
                       JOIN Credito.Garante g ON g.IdGarante = s.IdGarante
                       WHERE g.IdCliente = s.IdCliente OR g.Identificacion = c.Identificacion)
                THROW 55002, N'El garante no puede ser el mismo cliente que solicita el crédito.', 1;
        END;
GO

        CREATE   TRIGGER Credito.trg_ReporteBuro_SoloInsercion ON Credito.ReporteBuro
        AFTER UPDATE, DELETE AS
        BEGIN
            SET NOCOUNT ON;
            IF EXISTS (SELECT 1 FROM deleted)
                THROW 57501, N'Un reporte de buró no se modifica ni se elimina.', 1;
        END;
GO
CREATE   TRIGGER Cuentas.trg_Cuenta_ClienteActivo
        ON Cuentas.Cuenta
        AFTER INSERT
        AS
        BEGIN
            SET NOCOUNT ON;
            IF EXISTS (SELECT 1 FROM inserted i JOIN Clientes.Cliente c ON c.IdCliente = i.IdCliente WHERE c.Estado <> 'Activo')
                THROW 52001, N'Solo se puede abrir una cuenta a un cliente en estado Activo (evaluación de riesgo aprobada).', 1;
        END;
GO
