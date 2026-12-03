SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57508, 'Falta confirmar la base destino de representacion empresarial.', 1;

-- Reconoce instalaciones manuales completas sin recrear los objetos ni sus datos.
IF COL_LENGTH('Clientes.Cliente', 'FechaConstitucion') IS NOT NULL
    OR OBJECT_ID('Clientes.RepresentacionEmpresarial', 'U') IS NOT NULL
    OR OBJECT_ID('Clientes.RepresentanteEmpresarial', 'U') IS NOT NULL
    OR OBJECT_ID('Clientes.ConsentimientoEmpresarial', 'U') IS NOT NULL
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM sys.columns
        WHERE object_id = OBJECT_ID('Clientes.Cliente')
            AND name = 'FechaConstitucion' AND system_type_id = TYPE_ID('date') AND is_nullable = 1
    ) OR NOT EXISTS (
        SELECT 1 FROM sys.columns
        WHERE object_id = OBJECT_ID('Clientes.Cliente')
            AND name = 'FechaNacimiento' AND system_type_id = TYPE_ID('date') AND is_nullable = 1
    ) OR EXISTS (
        SELECT 1 FROM (VALUES
        ('RepresentacionEmpresarial', 'IdVersion'),
        ('RepresentacionEmpresarial', 'IdCliente'),
        ('RepresentacionEmpresarial', 'FechaInicio'),
        ('RepresentacionEmpresarial', 'FechaFin'),
        ('RepresentacionEmpresarial', 'MinimoFirmantes'),
        ('RepresentacionEmpresarial', 'RegistradoPor'),
        ('RepresentacionEmpresarial', 'FechaRegistro'),
        ('RepresentanteEmpresarial', 'IdVersion'),
        ('RepresentanteEmpresarial', 'IdRepresentante'),
        ('RepresentanteEmpresarial', 'Cargo'),
        ('RepresentanteEmpresarial', 'Obligatorio'),
        ('RepresentanteEmpresarial', 'FechaNombramiento'),
        ('RepresentanteEmpresarial', 'FinPeriodo'),
        ('RepresentanteEmpresarial', 'TipoRespaldo'),
        ('RepresentanteEmpresarial', 'Respaldo'),
        ('RepresentanteEmpresarial', 'TipoRespaldoContinuidad'),
        ('RepresentanteEmpresarial', 'RespaldoContinuidad'),
        ('ConsentimientoEmpresarial', 'IdVersion'),
        ('ConsentimientoEmpresarial', 'IdFirmante'),
        ('ConsentimientoEmpresarial', 'VersionTexto'),
        ('ConsentimientoEmpresarial', 'FechaFirma'),
        ('ConsentimientoEmpresarial', 'TipoRespaldo'),
        ('ConsentimientoEmpresarial', 'Respaldo'),
        ('ConsentimientoEmpresarial', 'VerificadoPor'),
        ('ConsentimientoEmpresarial', 'FechaVerificacion')
        ) AS esperado(tabla, columna)
        WHERE COL_LENGTH('Clientes.' + esperado.tabla, esperado.columna) IS NULL
    ) OR EXISTS (
        SELECT 1 FROM (VALUES
            ('Cliente', 'CK_Cliente_Natural_FechaNacimiento'),
            ('RepresentacionEmpresarial', 'CK_RepresentacionEmpresarial_Fechas'),
            ('RepresentanteEmpresarial', 'CK_RepresentanteEmpresarial_Periodo'),
            ('RepresentanteEmpresarial', 'CK_RepresentanteEmpresarial_Continuidad')
        ) AS esperado(tabla, restriccion)
        WHERE NOT EXISTS (
            SELECT 1 FROM sys.check_constraints
            WHERE parent_object_id = OBJECT_ID('Clientes.' + esperado.tabla)
                AND name = esperado.restriccion AND is_disabled = 0 AND is_not_trusted = 0
        )
    ) OR NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE object_id = OBJECT_ID('Clientes.RepresentacionEmpresarial')
            AND name = 'UX_RepresentacionEmpresarial_Vigente'
            AND is_unique = 1 AND has_filter = 1 AND is_disabled = 0
    ) OR NOT EXISTS (
        SELECT 1 FROM sys.foreign_keys
        WHERE parent_object_id = OBJECT_ID('Clientes.ConsentimientoEmpresarial')
            AND referenced_object_id = OBJECT_ID('Clientes.RepresentanteEmpresarial')
            AND name = 'FK_ConsentimientoEmpresarial_Firmante'
            AND is_disabled = 0 AND is_not_trusted = 0
    )
        THROW 57508, 'La instalacion previa de representacion empresarial esta incompleta.', 1;

    RETURN;
END;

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
