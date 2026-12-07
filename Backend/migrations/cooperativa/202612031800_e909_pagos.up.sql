SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57690, 'Confirme CooperativaDB para pagos E9-09.', 1;
IF OBJECT_ID(N'Credito.CreditoCuota', N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoCuotaPago', N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoCuotaMora', N'U') IS NULL
   OR COL_LENGTH(N'Credito.CreditoCuota', N'IdCredito') IS NULL
    THROW 57690, 'Falta el esquema base de E9-08/E9-11.', 1;
IF EXISTS (
    SELECT 1 FROM Credito.CreditoCuotaPago
    GROUP BY IdTransaccion, IdCuota HAVING COUNT_BIG(*) > 1
)
    THROW 57690, 'Hay pagos repetidos por transacción y cuota; concilie antes de continuar.', 1;
BEGIN TRANSACTION;

IF OBJECT_ID(N'Credito.CK_E909_CreditoCuota_Estado', N'C') IS NULL
BEGIN
    IF OBJECT_ID(N'Credito.CK_E908_CreditoCuota_Estado', N'C') IS NOT NULL
        ALTER TABLE Credito.CreditoCuota DROP CONSTRAINT CK_E908_CreditoCuota_Estado;
    IF OBJECT_ID(N'Credito.CK_CreditoCuota_Estado', N'C') IS NOT NULL
        ALTER TABLE Credito.CreditoCuota DROP CONSTRAINT CK_CreditoCuota_Estado;
    ALTER TABLE Credito.CreditoCuota WITH CHECK ADD CONSTRAINT CK_E909_CreditoCuota_Estado
        CHECK (Estado IN ('PAGADA','PENDIENTE','PARCIAL','VENCIDA','CANCELADA'));
END;

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CreditoCuotaPago')
               AND name=N'UX_E909_CuotaPago_Transaccion_Cuota')
    CREATE UNIQUE INDEX UX_E909_CuotaPago_Transaccion_Cuota
        ON Credito.CreditoCuotaPago(IdTransaccion,IdCuota);

IF COL_LENGTH(N'Credito.CreditoCuotaPago', N'EstadoCuotaAnterior') IS NULL
    ALTER TABLE Credito.CreditoCuotaPago ADD EstadoCuotaAnterior varchar(12) NULL;
IF COL_LENGTH(N'Credito.CreditoCuotaPago', N'EstadoCreditoAnterior') IS NULL
    ALTER TABLE Credito.CreditoCuotaPago ADD EstadoCreditoAnterior varchar(12) NULL;

IF OBJECT_ID(N'Credito.CreditoCuotaPagoMora', N'U') IS NULL
CREATE TABLE Credito.CreditoCuotaPagoMora (
    IdPagoMora bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_CreditoCuotaPagoMora PRIMARY KEY,
    IdCreditoCuotaPago bigint NOT NULL
        CONSTRAINT FK_CreditoCuotaPagoMora_Pago REFERENCES Credito.CreditoCuotaPago(IdCreditoCuotaPago),
    IdMora bigint NOT NULL
        CONSTRAINT FK_CreditoCuotaPagoMora_Mora REFERENCES Credito.CreditoCuotaMora(IdMora),
    MontoMora decimal(18,2) NOT NULL CONSTRAINT CK_CreditoCuotaPagoMora_Monto CHECK (MontoMora > 0),
    CONSTRAINT UQ_CreditoCuotaPagoMora_Pago_Mora UNIQUE(IdCreditoCuotaPago,IdMora)
);
IF COL_LENGTH(N'Credito.CreditoCuotaPagoMora',N'IdCreditoCuotaPago') IS NULL
   OR COL_LENGTH(N'Credito.CreditoCuotaPagoMora',N'IdMora') IS NULL
   OR COL_LENGTH(N'Credito.CreditoCuotaPagoMora',N'MontoMora') IS NULL
   OR NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name=N'FK_CreditoCuotaPagoMora_Pago')
   OR NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name=N'FK_CreditoCuotaPagoMora_Mora')
    THROW 57690, 'Credito.CreditoCuotaPagoMora existente incompatible.', 1;

IF OBJECT_ID(N'Credito.CreditoCuotaPagoReverso', N'U') IS NULL
CREATE TABLE Credito.CreditoCuotaPagoReverso (
    IdCreditoCuotaPago bigint NOT NULL CONSTRAINT PK_CreditoCuotaPagoReverso PRIMARY KEY
        CONSTRAINT FK_CreditoCuotaPagoReverso_Pago REFERENCES Credito.CreditoCuotaPago(IdCreditoCuotaPago),
    IdTransaccionReverso bigint NOT NULL
        CONSTRAINT FK_CreditoCuotaPagoReverso_Transaccion REFERENCES Transacciones.Transaccion(IdTransaccion),
    FechaReverso date NOT NULL,
    RegistradoPor int NOT NULL,
    FechaRegistroUTC datetime2(3) NOT NULL CONSTRAINT DF_CreditoCuotaPagoReverso_Fecha DEFAULT SYSUTCDATETIME()
);
IF COL_LENGTH(N'Credito.CreditoCuotaPagoReverso',N'IdTransaccionReverso') IS NULL
   OR NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name=N'FK_CreditoCuotaPagoReverso_Pago')
   OR NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name=N'FK_CreditoCuotaPagoReverso_Transaccion')
    THROW 57690, 'Credito.CreditoCuotaPagoReverso existente incompatible.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CreditoCuotaPagoReverso')
               AND name=N'UX_CreditoCuotaPagoReverso_Transaccion')
    CREATE UNIQUE INDEX UX_CreditoCuotaPagoReverso_Transaccion
        ON Credito.CreditoCuotaPagoReverso(IdTransaccionReverso,IdCreditoCuotaPago);

IF OBJECT_ID(N'Credito.CuentaPagoRubro', N'U') IS NULL
CREATE TABLE Credito.CuentaPagoRubro (
    IdCuentaPagoRubro bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_CuentaPagoRubro PRIMARY KEY,
    IdSubProducto int NOT NULL CONSTRAINT FK_CuentaPagoRubro_SubProducto REFERENCES ProductosFinancieros.SubProducto(IdSubProducto),
    CodigoRubro varchar(12) NOT NULL CONSTRAINT CK_CuentaPagoRubro_Rubro CHECK (CodigoRubro IN ('SEGUROS','IMPUESTOS')),
    IdCuentaContable int NOT NULL CONSTRAINT FK_CuentaPagoRubro_Cuenta REFERENCES Contabilidad.CuentasContables(IdCuentaContable),
    VigenciaDesde date NOT NULL,
    VigenciaHasta date NULL,
    IdSolicitud bigint NULL,
    CONSTRAINT CK_CuentaPagoRubro_Vigencia CHECK (VigenciaHasta IS NULL OR VigenciaHasta >= VigenciaDesde)
);
IF COL_LENGTH(N'Credito.CuentaPagoRubro',N'IdSubProducto') IS NULL
   OR COL_LENGTH(N'Credito.CuentaPagoRubro',N'CodigoRubro') IS NULL
   OR COL_LENGTH(N'Credito.CuentaPagoRubro',N'IdCuentaContable') IS NULL
   OR NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name=N'FK_CuentaPagoRubro_SubProducto')
   OR NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name=N'FK_CuentaPagoRubro_Cuenta')
    THROW 57690, 'Credito.CuentaPagoRubro existente incompatible.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CuentaPagoRubro')
               AND name=N'UX_CuentaPagoRubro_Vigente')
    CREATE UNIQUE INDEX UX_CuentaPagoRubro_Vigente
        ON Credito.CuentaPagoRubro(IdSubProducto,CodigoRubro) WHERE VigenciaHasta IS NULL;

-- La plantilla y los auxiliares se aprueban por el flujo institucional E4-03.
COMMIT TRANSACTION;
GO
