/* E10-04 (#507) · Partidas por red de pago y liquidaciones (CooperativaDB).
   PartidaRed: lo que cada red nos debe (Sentido C, cuenta 16909005) o le debemos
   (Sentido P, cuenta 25909010); una fila por (red, sentido, referencia del mensaje).
   LiquidacionRed: un archivo CSV de liquidación de una red; la huella SHA-256 del archivo
   impide importarlo dos veces. Sin PAN: la referencia es el RRN, STAN o autorización.
   Repetible: crea solo lo que falta. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58410, 'Confirme CooperativaDB para E10-04.', 1;
IF DB_NAME() <> N'CooperativaDB' THROW 58410, 'La migracion requiere CooperativaDB.', 1;
IF OBJECT_ID(N'ProductosFinancieros.Red', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.CuentasContables', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.AsientoContable', N'U') IS NULL
   OR OBJECT_ID(N'Transacciones.Transaccion', N'U') IS NULL
    THROW 58411, 'Falta el esquema de redes, contabilidad o transacciones.', 1;

BEGIN TRANSACTION;

IF OBJECT_ID(N'ATM.LiquidacionRed', N'U') IS NULL
    CREATE TABLE ATM.LiquidacionRed (
        IdLiquidacionRed int IDENTITY(1,1) NOT NULL CONSTRAINT PK_LiquidacionRed PRIMARY KEY,
        IdRed int NOT NULL CONSTRAINT FK_LiquidacionRed_Red
            REFERENCES ProductosFinancieros.Red (IdRed),
        NombreArchivo varchar(200) NOT NULL,
        HuellaArchivo char(64) NOT NULL,
        IdCuentaContableBanco int NOT NULL CONSTRAINT FK_LiquidacionRed_Banco
            REFERENCES Contabilidad.CuentasContables (IdCuentaContable),
        Lineas nvarchar(max) NOT NULL CONSTRAINT CK_LiquidacionRed_Lineas CHECK (ISJSON(Lineas) = 1),
        CantidadLineas int NOT NULL CONSTRAINT CK_LiquidacionRed_Cantidad CHECK (CantidadLineas > 0),
        Estado varchar(10) NOT NULL CONSTRAINT DF_LiquidacionRed_Estado DEFAULT ('Importada')
            CONSTRAINT CK_LiquidacionRed_Estado CHECK (Estado IN ('Importada', 'Aplicada')),
        IdAsientoContable int NULL CONSTRAINT FK_LiquidacionRed_Asiento
            REFERENCES Contabilidad.AsientoContable (IdAsientoContable),
        FechaContableAplicacion date NULL,
        CargadoPor int NOT NULL,
        FechaCarga datetime2(3) NOT NULL CONSTRAINT DF_LiquidacionRed_Carga DEFAULT (SYSUTCDATETIME()),
        AplicadoPor int NULL,
        FechaAplicada datetime2(3) NULL,
        CONSTRAINT UQ_LiquidacionRed_Huella UNIQUE (IdRed, HuellaArchivo),
        CONSTRAINT CK_LiquidacionRed_Aplicada CHECK (
            (Estado = 'Importada' AND AplicadoPor IS NULL AND FechaAplicada IS NULL
                AND FechaContableAplicacion IS NULL)
            OR (Estado = 'Aplicada' AND AplicadoPor IS NOT NULL AND FechaAplicada IS NOT NULL
                AND FechaContableAplicacion IS NOT NULL)
        )
    );

IF OBJECT_ID(N'ATM.PartidaRed', N'U') IS NULL
    CREATE TABLE ATM.PartidaRed (
        IdPartidaRed bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_PartidaRed PRIMARY KEY,
        IdRed int NOT NULL CONSTRAINT FK_PartidaRed_Red REFERENCES ProductosFinancieros.Red (IdRed),
        Sentido char(1) NOT NULL CONSTRAINT CK_PartidaRed_Sentido CHECK (Sentido IN ('C', 'P')),
        Referencia varchar(40) NOT NULL,
        Monto decimal(18,2) NOT NULL CONSTRAINT CK_PartidaRed_Monto CHECK (Monto > 0),
        Fecha date NOT NULL,
        IdTransaccion bigint NULL CONSTRAINT FK_PartidaRed_Transaccion
            REFERENCES Transacciones.Transaccion (IdTransaccion),
        IdLiquidacionRed int NULL CONSTRAINT FK_PartidaRed_Liquidacion
            REFERENCES ATM.LiquidacionRed (IdLiquidacionRed),
        Estado varchar(10) NOT NULL CONSTRAINT DF_PartidaRed_Estado DEFAULT ('Abierta')
            CONSTRAINT CK_PartidaRed_Estado CHECK (Estado IN ('Abierta', 'Liquidada')),
        CONSTRAINT UQ_PartidaRed UNIQUE (IdRed, Sentido, Referencia),
        CONSTRAINT CK_PartidaRed_Liquidada CHECK (
            (Estado = 'Abierta' AND IdLiquidacionRed IS NULL)
            OR (Estado = 'Liquidada' AND IdLiquidacionRed IS NOT NULL)
        )
    );

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'ATM.PartidaRed')
               AND name = N'IX_PartidaRed_Estado')
    EXEC (N'CREATE INDEX IX_PartidaRed_Estado ON ATM.PartidaRed (Estado, IdRed)
            INCLUDE (Sentido, Monto, Fecha, IdLiquidacionRed)');

COMMIT TRANSACTION;
