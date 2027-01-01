-- multientidad: una-vez
/* GOB-I03 (#1027) · Autorización del aporte automático, sus cobros por período y el tipo de
   transacción. No mueve dinero: la tarea que cobra nace inactiva (seguridad/202612311602) y
   exige la plantilla contable APORTE_DESDE_AHORRO, que se aprueba aparte. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme la base destino de GOB-I03.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Cuentas') AND is_enabled = 1)
    THROW 57991, N'Requiere aislamiento activo de Cuentas.', 1;
IF OBJECT_ID(N'Cuentas.CertificadoAportacion', N'U') IS NULL
    THROW 57991, N'Requiere el libro de certificados de GOB-I02.', 1;

BEGIN TRANSACTION;
INSERT Catalogo.ClaseDocumentoCliente (Codigo, Nombre, ObligatorioNatural, ObligatorioJuridico)
SELECT 'AUTORIZACION_DEBITO', N'Autorización de débito automático', 0, 0
WHERE NOT EXISTS (SELECT 1 FROM Catalogo.ClaseDocumentoCliente WITH (UPDLOCK, HOLDLOCK)
                  WHERE Codigo = 'AUTORIZACION_DEBITO');
-- La reversa la deja inactiva
UPDATE Catalogo.ClaseDocumentoCliente SET Estado = 'A'
WHERE Codigo = 'AUTORIZACION_DEBITO' AND Estado = 'I';

IF OBJECT_ID(N'Cuentas.AporteAutomatico', N'U') IS NULL
BEGIN
    CREATE TABLE Cuentas.AporteAutomatico (
        IdEntidad smallint NOT NULL CONSTRAINT DF_AporteAutomatico_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdAporteAutomatico bigint IDENTITY NOT NULL,
        IdCuenta int NOT NULL,
        IdCuentaAhorro int NOT NULL,
        IdCliente int NOT NULL,
        IdAgencia char(3) NOT NULL,
        Modalidad varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Dia tinyint NULL,
        IdCredito bigint NULL,
        Monto decimal(18,2) NOT NULL,
        VigenciaDesde date NOT NULL,
        VigenciaHasta date NOT NULL,
        IdArchivo bigint NOT NULL,
        Estado varchar(12) COLLATE Latin1_General_100_BIN2 NOT NULL
            CONSTRAINT DF_AporteAutomatico_Estado DEFAULT 'PENDIENTE',
        RegistradoPor int NOT NULL,
        RegistradoUtc datetime2(3) NOT NULL
            CONSTRAINT DF_AporteAutomatico_Registrado DEFAULT SYSUTCDATETIME(),
        VerificadoPor int NULL,
        VerificadoUtc datetime2(3) NULL,
        SuspendidoPor int NULL,
        SuspendidoUtc datetime2(3) NULL,
        MotivoSuspension nvarchar(300) NULL,
        CONSTRAINT PK_AporteAutomatico PRIMARY KEY (IdAporteAutomatico, IdEntidad),
        CONSTRAINT FK_AporteAutomatico_Cuenta FOREIGN KEY (IdCuenta, IdEntidad)
            REFERENCES Cuentas.Cuenta(IdCuenta, IdEntidad),
        CONSTRAINT FK_AporteAutomatico_Ahorro FOREIGN KEY (IdCuentaAhorro, IdEntidad)
            REFERENCES Cuentas.Cuenta(IdCuenta, IdEntidad),
        CONSTRAINT FK_AporteAutomatico_Cliente FOREIGN KEY (IdCliente, IdEntidad)
            REFERENCES Clientes.Cliente(IdCliente, IdEntidad),
        CONSTRAINT FK_AporteAutomatico_Credito FOREIGN KEY (IdCredito, IdEntidad)
            REFERENCES Credito.Credito(IdCredito, IdEntidad),
        CONSTRAINT FK_AporteAutomatico_Archivo FOREIGN KEY (IdArchivo, IdEntidad)
            REFERENCES Clientes.ClienteArchivo(IdArchivo, IdEntidad),
        CONSTRAINT CK_AporteAutomatico_Cuentas CHECK (IdCuenta <> IdCuentaAhorro),
        CONSTRAINT CK_AporteAutomatico_Modalidad CHECK (
            (Modalidad = 'DIA_FIJO' AND Dia IS NOT NULL AND Dia BETWEEN 1 AND 28 AND IdCredito IS NULL)
            OR (Modalidad = 'CON_CUOTA' AND Dia IS NULL AND IdCredito IS NOT NULL)),
        CONSTRAINT CK_AporteAutomatico_Monto CHECK (Monto > 0),
        CONSTRAINT CK_AporteAutomatico_Vigencia CHECK (
            VigenciaHasta >= VigenciaDesde AND VigenciaHasta <= DATEADD(YEAR, 2, VigenciaDesde)),
        CONSTRAINT CK_AporteAutomatico_Estado
            CHECK (Estado IN ('PENDIENTE', 'ACTIVA', 'RECHAZADA', 'SUSPENDIDA', 'VENCIDA')),
        CONSTRAINT CK_AporteAutomatico_Verificacion CHECK (
            (VerificadoPor IS NULL AND VerificadoUtc IS NULL AND Estado NOT IN ('ACTIVA', 'RECHAZADA'))
            OR (VerificadoPor IS NOT NULL AND VerificadoUtc IS NOT NULL
                AND VerificadoPor <> RegistradoPor)),
        CONSTRAINT CK_AporteAutomatico_Suspension CHECK (
            Estado <> 'SUSPENDIDA' OR (SuspendidoPor IS NOT NULL AND SuspendidoUtc IS NOT NULL
                                       AND MotivoSuspension IS NOT NULL))
    );
    -- Una sola autorización en curso por cuenta de certificados
    CREATE UNIQUE INDEX UX_AporteAutomatico_EnCurso
        ON Cuentas.AporteAutomatico(IdEntidad, IdCuenta) WHERE Estado IN ('PENDIENTE', 'ACTIVA');
    CREATE INDEX IX_AporteAutomatico_Activa
        ON Cuentas.AporteAutomatico(IdEntidad, IdAporteAutomatico)
        INCLUDE (VigenciaDesde, VigenciaHasta) WHERE Estado = 'ACTIVA';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Cuentas', @level1type=N'TABLE', @level1name=N'AporteAutomatico';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Cuentas
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Cuentas.AporteAutomatico,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Cuentas.AporteAutomatico;');
END;

IF OBJECT_ID(N'Cuentas.AporteAutomaticoCobro', N'U') IS NULL
BEGIN
    CREATE TABLE Cuentas.AporteAutomaticoCobro (
        IdEntidad smallint NOT NULL CONSTRAINT DF_AporteAutomaticoCobro_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdCobro bigint IDENTITY NOT NULL,
        IdAporteAutomatico bigint NOT NULL,
        IdCuenta int NOT NULL,
        Periodo int NOT NULL,
        Monto decimal(18,2) NOT NULL,
        Estado varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL,
        CodigoMotivo varchar(60) COLLATE Latin1_General_100_BIN2 NULL,
        Intentos smallint NOT NULL,
        PrimerIntento date NOT NULL,
        UltimoIntento date NOT NULL,
        IdTransaccion bigint NULL,
        CONSTRAINT PK_AporteAutomaticoCobro PRIMARY KEY (IdCobro, IdEntidad),
        -- Por cuenta y no por autorización: cambiarla a mitad de mes no cobra dos veces
        CONSTRAINT UQ_AporteAutomaticoCobro_Periodo UNIQUE (IdEntidad, IdCuenta, Periodo),
        CONSTRAINT FK_AporteAutomaticoCobro_Autorizacion FOREIGN KEY (IdAporteAutomatico, IdEntidad)
            REFERENCES Cuentas.AporteAutomatico(IdAporteAutomatico, IdEntidad),
        CONSTRAINT FK_AporteAutomaticoCobro_Cuenta FOREIGN KEY (IdCuenta, IdEntidad)
            REFERENCES Cuentas.Cuenta(IdCuenta, IdEntidad),
        CONSTRAINT FK_AporteAutomaticoCobro_Transaccion FOREIGN KEY (IdTransaccion, IdEntidad)
            REFERENCES Transacciones.Transaccion(IdTransaccion, IdEntidad),
        CONSTRAINT CK_AporteAutomaticoCobro_Periodo
            CHECK (Periodo BETWEEN 202601 AND 999912 AND Periodo % 100 BETWEEN 1 AND 12),
        CONSTRAINT CK_AporteAutomaticoCobro_Monto CHECK (Monto > 0),
        CONSTRAINT CK_AporteAutomaticoCobro_Intentos
            CHECK (Intentos > 0 AND UltimoIntento >= PrimerIntento),
        CONSTRAINT CK_AporteAutomaticoCobro_Estado CHECK (
            (Estado IN ('COBRADO', 'REVERSADO') AND IdTransaccion IS NOT NULL AND CodigoMotivo IS NULL)
            OR (Estado IN ('PENDIENTE', 'OMITIDO') AND IdTransaccion IS NULL AND CodigoMotivo IS NOT NULL))
    );
    CREATE UNIQUE INDEX UX_AporteAutomaticoCobro_Transaccion
        ON Cuentas.AporteAutomaticoCobro(IdEntidad, IdTransaccion) WHERE IdTransaccion IS NOT NULL;
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Cuentas', @level1type=N'TABLE', @level1name=N'AporteAutomaticoCobro';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Cuentas
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Cuentas.AporteAutomaticoCobro,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Cuentas.AporteAutomaticoCobro;');
END;
IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE target_object_id IN (OBJECT_ID(N'Cuentas.AporteAutomatico'),
                               OBJECT_ID(N'Cuentas.AporteAutomaticoCobro'))
      AND operation IS NULL AND predicate_type_desc IN ('FILTER', 'BLOCK')) <> 4
    THROW 57993, N'Falta aislamiento en las tablas de aportes automáticos.', 1;

IF EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion WITH (UPDLOCK, HOLDLOCK)
           WHERE CodigoTipo = 'Aporte_Debito_Ahorro'
             AND (Naturaleza IS NULL OR Naturaleza <> 'D' OR AfectaSaldo <> 1 OR Estado <> 'A'))
    THROW 57992, N'El tipo Aporte_Debito_Ahorro existente es incompatible.', 1;
INSERT Transacciones.TipoTransaccion (CodigoTipo, Nombre, Naturaleza, AfectaSaldo)
SELECT 'Aporte_Debito_Ahorro', N'Aporte a certificados debitado de ahorro', 'D', 1
WHERE NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion
                  WHERE CodigoTipo = 'Aporte_Debito_Ahorro');

DECLARE @sis int = (SELECT IdCanal FROM Canal.Canal
                    WHERE CodigoCanal = 'SIS' AND Estado = 'A' AND RequiereJornadaCaja = 0);
IF @sis IS NULL
    THROW 57992, N'Falta el canal SIS activo.', 1;
IF EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal WITH (UPDLOCK, HOLDLOCK)
           WHERE PrefijoComprobante = 'APA' AND CodigoTipo <> 'Aporte_Debito_Ahorro')
    THROW 57992, N'Otra operación ya usa el prefijo APA.', 1;
INSERT Transacciones.TipoTransaccionCanal
    (CodigoTipo, IdCanal, Permitido, CodigoProcesamiento, CodigoTipoAsiento, CodigoMovimientoCaja, PrefijoComprobante)
SELECT 'Aporte_Debito_Ahorro', @sis, 1, '400000', 'APORTE_DESDE_AHORRO', NULL, 'APA'
WHERE NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal
                  WHERE CodigoTipo = 'Aporte_Debito_Ahorro' AND IdCanal = @sis);

IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
BEGIN
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Cuentas.AporteAutomatico TO multientidad_aplicacion;
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Cuentas.AporteAutomaticoCobro TO multientidad_aplicacion;
END;
COMMIT TRANSACTION;
