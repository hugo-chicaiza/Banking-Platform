-- multientidad: una-vez
/* GOB-I02 · Motivos oficiales de aportación, libro de certificados y códigos de verificación.
   La edición de la tabla 33 se guarda como la publica /catalogos/oficiales: su huella es la
   misma que calcula ese módulo, así que volver a cargarla allí no cambia nada. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme la base destino de GOB-I02.', 1;
IF (SELECT COUNT(*) FROM sys.security_policies
    WHERE object_id IN (OBJECT_ID(N'Aislamiento.Entidad_Cuentas'),
                        OBJECT_ID(N'Aislamiento.Entidad_Seguridad')) AND is_enabled = 1) <> 2
    THROW 57991, N'Requiere aislamiento activo de Cuentas y Seguridad.', 1;
IF OBJECT_ID(N'Catalogo.ValorOficial', N'U') IS NULL
    THROW 57991, N'Requiere los catálogos oficiales de PAR-I02.', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (SELECT 1 FROM Catalogo.EdicionOficial WITH (UPDLOCK, HOLDLOCK)
               WHERE Catalogo = 'seps-tabla-33')
BEGIN
    INSERT Catalogo.EdicionOficial (Catalogo, VigenciaDesde, Version, Fuente, Huella, Total)
    VALUES ('seps-tabla-33', '20260115', '33.0',
            N'https://www.seps.gob.ec/wp-content/uploads/Manual-Tecnico-de-Tablas-de-Informacio%CC%81n-versio%CC%81n-33.0-actualizado-al-15-de-enero-de-2026.pdf',
            0xC75D48493D4CB213395E45BF3F3BDF5D8E802A7A30B739C03DDCE239A563E641, 7);
    INSERT Catalogo.ValorOficial (Catalogo, VigenciaDesde, Codigo, Nombre)
    VALUES ('seps-tabla-33', '20260115', 'CA', N'Aumentos'),
           ('seps-tabla-33', '20260115', 'CD', N'Disminución'),
           ('seps-tabla-33', '20260115', 'NS', N'Nuevos socios o clientes'),
           ('seps-tabla-33', '20260115', 'PE', N'Por exclusión'),
           ('seps-tabla-33', '20260115', 'PF', N'Por fallecimiento'),
           ('seps-tabla-33', '20260115', 'PJ', N'Pérdida de personería jurídica'),
           ('seps-tabla-33', '20260115', 'RV', N'Retiro voluntario');
END;
IF (SELECT COUNT(*) FROM Catalogo.ValorOficial
    WHERE Catalogo = 'seps-tabla-33' AND Codigo IN ('NS', 'CA')) < 2
    THROW 57992, N'La tabla 33 instalada no tiene los motivos de aporte.', 1;

-- El tope individual no se puede configurar sobre el 5 % (K-CTB-108)
UPDATE Parametros.Parametro SET ValorMaximo = 5
WHERE Clave = 'CTA_APORTE_TOPE_PORCENTAJE' AND ValorMaximo > 5;
INSERT Parametros.Parametro
    (Clave, Modulo, Descripcion, TipoDato, Unidad, ValorMinimo, ValorMaximo, EsSensible)
SELECT v.Clave, 'Cuentas', v.Descripcion, v.TipoDato, v.Unidad, v.Minimo, NULL, 1
FROM (VALUES
    ('CTA_CAPITAL_SOCIAL_MINIMO', N'Capital social por debajo del cual se alerta',
     'Decimal', 'USD', 200000),
    ('CTA_CAPITAL_MINIMO_EXENTO',
     N'Conversión, fusión o liquidación voluntaria en curso: el capital mínimo no es incumplimiento',
     'Booleano', NULL, NULL)
) AS v(Clave, Descripcion, TipoDato, Unidad, Minimo)
WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro AS p WITH (UPDLOCK, HOLDLOCK)
                  WHERE p.Clave = v.Clave COLLATE Latin1_General_100_BIN2);

IF OBJECT_ID(N'Cuentas.CertificadoAportacion', N'U') IS NULL
BEGIN
    CREATE TABLE Cuentas.CertificadoAportacion (
        IdEntidad smallint NOT NULL CONSTRAINT DF_CertificadoAportacion_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdCertificado bigint IDENTITY NOT NULL,
        Numero int NOT NULL,
        IdCuenta int NOT NULL,
        IdCliente int NOT NULL,
        IdTransaccion bigint NOT NULL,
        Motivo char(2) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Monto decimal(18,2) NOT NULL,
        FechaEmision date NOT NULL,
        Estado varchar(12) COLLATE Latin1_General_100_BIN2 NOT NULL
            CONSTRAINT DF_CertificadoAportacion_Estado DEFAULT 'VIGENTE',
        Huella binary(32) NOT NULL,
        CONSTRAINT PK_CertificadoAportacion PRIMARY KEY (IdCertificado, IdEntidad),
        CONSTRAINT UQ_CertificadoAportacion_Numero UNIQUE (IdEntidad, Numero),
        CONSTRAINT UQ_CertificadoAportacion_Transaccion UNIQUE (IdEntidad, IdTransaccion),
        CONSTRAINT FK_CertificadoAportacion_Cuenta FOREIGN KEY (IdCuenta, IdEntidad)
            REFERENCES Cuentas.Cuenta(IdCuenta, IdEntidad),
        CONSTRAINT FK_CertificadoAportacion_Cliente FOREIGN KEY (IdCliente, IdEntidad)
            REFERENCES Clientes.Cliente(IdCliente, IdEntidad),
        CONSTRAINT FK_CertificadoAportacion_Transaccion FOREIGN KEY (IdTransaccion, IdEntidad)
            REFERENCES Transacciones.Transaccion(IdTransaccion, IdEntidad),
        CONSTRAINT CK_CertificadoAportacion_Numero CHECK (Numero > 0),
        CONSTRAINT CK_CertificadoAportacion_Monto CHECK (Monto > 0),
        CONSTRAINT CK_CertificadoAportacion_Motivo CHECK (Motivo IN ('NS', 'CA')),
        CONSTRAINT CK_CertificadoAportacion_Estado
            CHECK (Estado IN ('VIGENTE', 'ANULADO', 'REDIMIDO', 'TRANSFERIDO'))
    );
    CREATE INDEX IX_CertificadoAportacion_Cuenta
        ON Cuentas.CertificadoAportacion(IdEntidad, IdCuenta, Numero);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Cuentas', @level1type=N'TABLE', @level1name=N'CertificadoAportacion';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Cuentas
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Cuentas.CertificadoAportacion,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Cuentas.CertificadoAportacion;');
END;

-- Historial: solo se agrega
IF OBJECT_ID(N'Cuentas.CertificadoMovimiento', N'U') IS NULL
BEGIN
    CREATE TABLE Cuentas.CertificadoMovimiento (
        IdEntidad smallint NOT NULL CONSTRAINT DF_CertificadoMovimiento_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdMovimiento bigint IDENTITY NOT NULL,
        IdCertificado bigint NOT NULL,
        Tipo varchar(14) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Motivo char(2) COLLATE Latin1_General_100_BIN2 NULL,
        IdTransaccion bigint NOT NULL,
        FechaUtc datetime2(3) NOT NULL
            CONSTRAINT DF_CertificadoMovimiento_Fecha DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_CertificadoMovimiento PRIMARY KEY (IdMovimiento, IdEntidad),
        CONSTRAINT FK_CertificadoMovimiento_Certificado FOREIGN KEY (IdCertificado, IdEntidad)
            REFERENCES Cuentas.CertificadoAportacion(IdCertificado, IdEntidad),
        CONSTRAINT FK_CertificadoMovimiento_Transaccion FOREIGN KEY (IdTransaccion, IdEntidad)
            REFERENCES Transacciones.Transaccion(IdTransaccion, IdEntidad),
        CONSTRAINT CK_CertificadoMovimiento_Tipo
            CHECK (Tipo IN ('EMISION', 'ANULACION', 'REDENCION', 'TRANSFERENCIA')),
        CONSTRAINT CK_CertificadoMovimiento_Motivo
            CHECK (Motivo IN ('NS', 'CA', 'CD', 'PE', 'PF', 'RV', 'PJ'))
    );
    CREATE INDEX IX_CertificadoMovimiento_Certificado
        ON Cuentas.CertificadoMovimiento(IdEntidad, IdCertificado, IdMovimiento);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Cuentas', @level1type=N'TABLE', @level1name=N'CertificadoMovimiento';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Cuentas
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Cuentas.CertificadoMovimiento,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Cuentas.CertificadoMovimiento;');
END;

-- Común a todos los documentos verificables. Guarda la huella del código, nunca el código
IF OBJECT_ID(N'Seguridad.CodigoVerificacion', N'U') IS NULL
BEGIN
    CREATE TABLE Seguridad.CodigoVerificacion (
        IdEntidad smallint NOT NULL CONSTRAINT DF_CodigoVerificacion_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        HashCodigo binary(32) NOT NULL,
        Tipo varchar(40) COLLATE Latin1_General_100_BIN2 NOT NULL,
        IdDocumento bigint NOT NULL,
        EmitidoUtc datetime2(3) NOT NULL
            CONSTRAINT DF_CodigoVerificacion_Emitido DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_CodigoVerificacion PRIMARY KEY (IdEntidad, HashCodigo)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Seguridad', @level1type=N'TABLE', @level1name=N'CodigoVerificacion';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.CodigoVerificacion,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.CodigoVerificacion;');
END;

IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE target_object_id IN (OBJECT_ID(N'Cuentas.CertificadoAportacion'),
                               OBJECT_ID(N'Cuentas.CertificadoMovimiento'),
                               OBJECT_ID(N'Seguridad.CodigoVerificacion'))
      AND operation IS NULL AND predicate_type_desc IN ('FILTER', 'BLOCK')) <> 6
    THROW 57993, N'Falta aislamiento en las tablas de certificados.', 1;
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
BEGIN
    GRANT SELECT, INSERT ON OBJECT::Cuentas.CertificadoAportacion TO multientidad_aplicacion;
    GRANT UPDATE ON OBJECT::Cuentas.CertificadoAportacion (Estado) TO multientidad_aplicacion;
    GRANT SELECT, INSERT ON OBJECT::Cuentas.CertificadoMovimiento TO multientidad_aplicacion;
    GRANT SELECT, INSERT ON OBJECT::Seguridad.CodigoVerificacion TO multientidad_aplicacion;
END;
COMMIT TRANSACTION;
