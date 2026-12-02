SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57508, 'Falta confirmar la base destino de representacion empresarial.', 1;

BEGIN TRANSACTION;

ALTER TABLE Clientes.Cliente ADD FechaConstitucion date NULL;
ALTER TABLE Clientes.Cliente ALTER COLUMN FechaNacimiento date NULL;
ALTER TABLE Clientes.Cliente WITH CHECK ADD CONSTRAINT CK_Cliente_Natural_FechaNacimiento
    CHECK (TipoCliente <> 'Natural' OR FechaNacimiento IS NOT NULL);

CREATE TABLE Clientes.RepresentacionEmpresarial (
    IdVersion int IDENTITY(1,1) NOT NULL PRIMARY KEY,
    IdCliente int NOT NULL REFERENCES Clientes.Cliente(IdCliente),
    FechaInicio date NOT NULL,
    FechaFin date NULL,
    MinimoFirmantes int NOT NULL CHECK (MinimoFirmantes > 0),
    RegistradoPor int NOT NULL,
    FechaRegistro datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT CK_RepresentacionEmpresarial_Fechas
        CHECK (FechaFin IS NULL OR FechaFin >= FechaInicio),
    CONSTRAINT UQ_RepresentacionEmpresarial_Fecha UNIQUE (IdCliente, FechaInicio)
);

CREATE UNIQUE INDEX UX_RepresentacionEmpresarial_Vigente
    ON Clientes.RepresentacionEmpresarial(IdCliente) WHERE FechaFin IS NULL;

CREATE TABLE Clientes.RepresentanteEmpresarial (
    IdVersion int NOT NULL REFERENCES Clientes.RepresentacionEmpresarial(IdVersion),
    IdRepresentante int NOT NULL REFERENCES Clientes.Cliente(IdCliente),
    Cargo nvarchar(80) NOT NULL,
    Obligatorio bit NOT NULL,
    FechaNombramiento date NOT NULL,
    FinPeriodo date NULL,
    TipoRespaldo nvarchar(80) NOT NULL,
    Respaldo nvarchar(250) NOT NULL,
    TipoRespaldoContinuidad nvarchar(80) NULL,
    RespaldoContinuidad nvarchar(250) NULL,
    CONSTRAINT PK_RepresentanteEmpresarial PRIMARY KEY (IdVersion, IdRepresentante),
    CONSTRAINT CK_RepresentanteEmpresarial_Periodo
        CHECK (FinPeriodo IS NULL OR FinPeriodo >= FechaNombramiento),
    CONSTRAINT CK_RepresentanteEmpresarial_Continuidad CHECK (
        (TipoRespaldoContinuidad IS NULL AND RespaldoContinuidad IS NULL)
        OR (TipoRespaldoContinuidad IS NOT NULL AND RespaldoContinuidad IS NOT NULL)
    )
);

CREATE TABLE Clientes.ConsentimientoEmpresarial (
    IdVersion int NOT NULL,
    IdFirmante int NOT NULL,
    VersionTexto nvarchar(80) NOT NULL,
    FechaFirma date NOT NULL,
    TipoRespaldo nvarchar(80) NOT NULL,
    Respaldo nvarchar(250) NOT NULL,
    VerificadoPor int NOT NULL,
    FechaVerificacion datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_ConsentimientoEmpresarial PRIMARY KEY (IdVersion, IdFirmante),
    CONSTRAINT FK_ConsentimientoEmpresarial_Firmante FOREIGN KEY (IdVersion, IdFirmante)
        REFERENCES Clientes.RepresentanteEmpresarial(IdVersion, IdRepresentante)
);

COMMIT TRANSACTION;
