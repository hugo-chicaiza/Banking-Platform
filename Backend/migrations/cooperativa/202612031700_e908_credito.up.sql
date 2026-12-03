SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57680, 'Confirme la base destino de E9-08.', 1;
IF OBJECT_ID(N'Credito.CreditoDesembolso', N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoCuota', N'U') IS NULL
    THROW 57680, 'Faltan los objetos de credito preexistentes.', 1;
BEGIN TRANSACTION;
GO
IF OBJECT_ID(N'Credito.Credito', N'U') IS NULL
CREATE TABLE Credito.Credito (
    IdCredito            bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_Credito PRIMARY KEY,
    NumeroCredito        varchar(20)   NOT NULL CONSTRAINT UQ_Credito_Numero UNIQUE,
    IdSolicitud          bigint        NOT NULL CONSTRAINT UQ_Credito_Solicitud UNIQUE
                                       CONSTRAINT FK_Credito_Solicitud REFERENCES Credito.CreditoSolicitud (IdSolicitud),
    IdCliente            int           NOT NULL CONSTRAINT FK_Credito_Cliente REFERENCES Clientes.Cliente (IdCliente),
    IdSubProducto        int           NOT NULL CONSTRAINT FK_Credito_SubProducto REFERENCES ProductosFinancieros.SubProducto (IdSubProducto),
    IdAgencia            char(3)       NOT NULL CONSTRAINT FK_Credito_Agencia REFERENCES Organizacion.Agencia (IdAgencia),
    IdCuentaDesembolso   int           NOT NULL CONSTRAINT FK_Credito_Cuenta REFERENCES Cuentas.Cuenta (IdCuenta),
    MontoOriginal        decimal(18,2) NOT NULL CONSTRAINT CK_Credito_Monto CHECK (MontoOriginal > 0),
    CapitalPendiente     decimal(18,2) NOT NULL,
    TasaNominalAnual     decimal(6,4)  NOT NULL,
    Estado               varchar(15)   NOT NULL CONSTRAINT CK_Credito_Estado CHECK (Estado IN ('Vigente', 'Vencido', 'Cancelado', 'Anulado')),
    EstadoCartera        varchar(12)   NOT NULL CONSTRAINT CK_Credito_EstadoCartera CHECK (EstadoCartera IN ('PorVencer', 'NoDevenga', 'Vencida')),
    Condicion            varchar(15)   NOT NULL CONSTRAINT DF_Credito_Condicion DEFAULT ('Original')
                         CONSTRAINT CK_Credito_Condicion CHECK (Condicion IN ('Original', 'Refinanciada', 'Reestructurada')),
    DiasMora             smallint      NOT NULL CONSTRAINT DF_Credito_DiasMora DEFAULT (0),
    CategoriaRiesgo      varchar(3)    NULL,
    DebitoAutomatico     bit           NOT NULL CONSTRAINT DF_Credito_Debito DEFAULT (0),
    IdRetencionGarantia  bigint        NULL CONSTRAINT FK_Credito_Retencion REFERENCES Cuentas.Retencion (IdRetencion),
    FechaDesembolso      date          NOT NULL,
    FechaCancelacion     date          NULL,
    CreadoPor            int           NOT NULL,
    CONSTRAINT CK_Credito_Capital CHECK (CapitalPendiente >= 0 AND CapitalPendiente <= MontoOriginal)
);
GO
IF OBJECT_ID(N'Credito.CreditoEvento', N'U') IS NULL
CREATE TABLE Credito.CreditoEvento (
    IdEvento    bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_CreditoEvento PRIMARY KEY,
    IdCredito   bigint        NOT NULL CONSTRAINT FK_CreditoEvento_Credito REFERENCES Credito.Credito (IdCredito),
    TipoEvento  varchar(25)   NOT NULL,
    Detalle     varchar(500)  NOT NULL,
    UsuarioID   int           NULL,
    FechaUTC    datetime2     NOT NULL CONSTRAINT DF_CreditoEvento_Fecha DEFAULT (SYSUTCDATETIME())
);
GO
CREATE OR ALTER TRIGGER Credito.trg_CreditoEvento_Inmutable ON Credito.CreditoEvento AFTER UPDATE, DELETE AS
BEGIN SET NOCOUNT ON; THROW 57502, N'El historial del crédito no se modifica ni se elimina.', 1; END;
GO
IF COL_LENGTH(N'Credito.CreditoCuota', N'IdCredito') IS NULL
    ALTER TABLE Credito.CreditoCuota ADD IdCredito bigint NULL
        CONSTRAINT FK_CreditoCuota_Credito REFERENCES Credito.Credito(IdCredito);
IF COL_LENGTH(N'Credito.CreditoCuota', N'InteresPagado') IS NULL
    ALTER TABLE Credito.CreditoCuota ADD InteresPagado decimal(18,2) NOT NULL CONSTRAINT DF_Cuota_InteresPagado DEFAULT (0);
IF COL_LENGTH(N'Credito.CreditoCuota', N'SegurosPagados') IS NULL
    ALTER TABLE Credito.CreditoCuota ADD SegurosPagados decimal(18,2) NOT NULL CONSTRAINT DF_Cuota_SegurosPagados DEFAULT (0);
IF COL_LENGTH(N'Credito.CreditoCuota', N'ImpuestosPagados') IS NULL
    ALTER TABLE Credito.CreditoCuota ADD ImpuestosPagados decimal(18,2) NOT NULL CONSTRAINT DF_Cuota_ImpuestosPagados DEFAULT (0);
IF COL_LENGTH(N'Credito.CreditoDesembolso', N'IdCredito') IS NULL
    ALTER TABLE Credito.CreditoDesembolso ADD IdCredito bigint NULL
        CONSTRAINT FK_CreditoDesembolso_Credito REFERENCES Credito.Credito(IdCredito);
IF COL_LENGTH(N'Credito.CreditoDesembolso', N'ImpuestoRetenido') IS NULL
    ALTER TABLE Credito.CreditoDesembolso ADD ImpuestoRetenido decimal(18,2) NULL;
IF COL_LENGTH(N'Credito.CreditoDesembolso', N'MontoNeto') IS NULL
    ALTER TABLE Credito.CreditoDesembolso ADD MontoNeto decimal(18,2) NULL;
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CreditoCuota')
               AND name=N'UX_E908_Cuota_CreditoNumero')
    CREATE UNIQUE INDEX UX_E908_Cuota_CreditoNumero ON Credito.CreditoCuota(IdCredito,Numero) WHERE IdCredito IS NOT NULL;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CreditoDesembolso')
               AND name=N'UX_E908_Desembolso_Credito')
    CREATE UNIQUE INDEX UX_E908_Desembolso_Credito ON Credito.CreditoDesembolso(IdCredito) WHERE IdCredito IS NOT NULL;
COMMIT TRANSACTION;
GO
