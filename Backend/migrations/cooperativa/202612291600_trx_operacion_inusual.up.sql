-- multientidad: una-vez
/* #845 · Operaciones que se salen del perfil del cliente: quedan aquí, con el saldo reservado,
   hasta que el cliente confirme, rechace o venza el plazo. Crea también la definición de sus
   parámetros; los valores iniciales van en 202612291601, que recorre cada entidad.
   Aplicar antes de desplegar el backend: la transferencia de ventanilla consulta esta tabla. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Transacciones') AND is_enabled = 1)
    THROW 57953, N'Se requiere la politica de aislamiento activa de Transacciones.', 1;
IF OBJECT_ID(N'Parametros.Parametro', N'U') IS NULL OR OBJECT_ID(N'Cuentas.Retencion', N'U') IS NULL
    THROW 57953, N'Faltan los parametros (E0-09) o las retenciones de cuentas.', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.OperacionInusual', N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.OperacionInusual (
        IdEntidad smallint NOT NULL CONSTRAINT DF_OperacionInusual_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdOperacion bigint IDENTITY(1,1) NOT NULL,
        IdCliente int NOT NULL,
        IdCuenta int NOT NULL,
        IdCuentaDestino int NOT NULL,
        IdCanal int NOT NULL,
        TipoTransaccion varchar(30) NOT NULL,
        Monto decimal(18,2) NOT NULL,
        ComisionReservada decimal(18,2) NOT NULL,
        -- Misma intercalación que Transaccion.ClaveIdempotencia: las dos comparan igual.
        ClaveIdempotencia varchar(64) NOT NULL,
        Huella binary(32) NOT NULL,
        Contenido nvarchar(max) NOT NULL,
        HashContenido binary(32) NOT NULL,
        IdCajero int NOT NULL,
        IdJornadaCaja int NULL,
        IdAgencia char(3) NOT NULL,
        IdSolicitud bigint NULL,
        PerfilCantidad int NOT NULL,
        PerfilPromedio decimal(18,2) NOT NULL,
        Limite decimal(18,2) NOT NULL,
        Acumulado decimal(18,2) NOT NULL,
        Estado varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL
            CONSTRAINT DF_OperacionInusual_Estado DEFAULT 'Pendiente',
        -- Hora de Ecuador, como Transaccion.FechaHoraSistema.
        Creada datetime2(7) NOT NULL,
        Vence datetime2(7) NOT NULL,
        Resuelta datetime2(7) NULL,
        CodigoFallo varchar(60) COLLATE Latin1_General_100_BIN2 NULL,
        IdRetencion bigint NOT NULL,
        IdTransaccion bigint NULL,
        CONSTRAINT PK_OperacionInusual PRIMARY KEY (IdEntidad, IdOperacion),
        CONSTRAINT UQ_OperacionInusual_Clave UNIQUE (IdEntidad, IdCanal, ClaveIdempotencia),
        CONSTRAINT UQ_OperacionInusual_Retencion UNIQUE (IdEntidad, IdRetencion),
        CONSTRAINT FK_OperacionInusual_Cliente FOREIGN KEY (IdCliente, IdEntidad)
            REFERENCES Clientes.Cliente(IdCliente, IdEntidad),
        CONSTRAINT FK_OperacionInusual_Cuenta FOREIGN KEY (IdCuenta, IdEntidad)
            REFERENCES Cuentas.Cuenta(IdCuenta, IdEntidad),
        CONSTRAINT FK_OperacionInusual_Destino FOREIGN KEY (IdCuentaDestino, IdEntidad)
            REFERENCES Cuentas.Cuenta(IdCuenta, IdEntidad),
        CONSTRAINT FK_OperacionInusual_Canal FOREIGN KEY (IdCanal)
            REFERENCES Canal.Canal(IdCanal),
        CONSTRAINT FK_OperacionInusual_Tipo FOREIGN KEY (TipoTransaccion)
            REFERENCES Transacciones.TipoTransaccion(CodigoTipo),
        CONSTRAINT FK_OperacionInusual_Jornada FOREIGN KEY (IdJornadaCaja, IdEntidad)
            REFERENCES Caja.JornadasCaja(IdJornadaCaja, IdEntidad),
        CONSTRAINT FK_OperacionInusual_Agencia FOREIGN KEY (IdAgencia, IdEntidad)
            REFERENCES Organizacion.Agencia(IdAgencia, IdEntidad),
        CONSTRAINT FK_OperacionInusual_Retencion FOREIGN KEY (IdRetencion, IdEntidad)
            REFERENCES Cuentas.Retencion(IdRetencion, IdEntidad),
        CONSTRAINT FK_OperacionInusual_Transaccion FOREIGN KEY (IdTransaccion, IdEntidad)
            REFERENCES Transacciones.Transaccion(IdTransaccion, IdEntidad),
        CONSTRAINT CK_OperacionInusual_Cuentas CHECK (IdCuenta <> IdCuentaDestino),
        CONSTRAINT CK_OperacionInusual_Importes CHECK (Monto > 0 AND ComisionReservada >= 0),
        CONSTRAINT CK_OperacionInusual_Clave CHECK (LEN(ClaveIdempotencia) > 0),
        CONSTRAINT CK_OperacionInusual_Contenido CHECK (ISJSON(Contenido) = 1),
        CONSTRAINT CK_OperacionInusual_Perfil CHECK (
            PerfilCantidad >= 0 AND PerfilPromedio >= 0 AND Limite > 0 AND Acumulado > Limite),
        CONSTRAINT CK_OperacionInusual_Plazo CHECK (Vence > Creada),
        CONSTRAINT CK_OperacionInusual_Estado CHECK (
            Estado IN ('Pendiente','Confirmada','Rechazada','Expirada','Fallida')),
        CONSTRAINT CK_OperacionInusual_Resuelta CHECK (
            (Estado = 'Pendiente' AND Resuelta IS NULL)
            OR (Estado <> 'Pendiente' AND Resuelta IS NOT NULL AND Resuelta >= Creada)),
        CONSTRAINT CK_OperacionInusual_Transaccion CHECK (
            (Estado = 'Confirmada' AND IdTransaccion IS NOT NULL)
            OR (Estado <> 'Confirmada' AND IdTransaccion IS NULL)),
        CONSTRAINT CK_OperacionInusual_Fallo CHECK (
            (Estado = 'Fallida' AND CodigoFallo IS NOT NULL)
            OR (Estado <> 'Fallida' AND CodigoFallo IS NULL))
    );
    CREATE INDEX IX_OperacionInusual_Cliente
        ON Transacciones.OperacionInusual(IdEntidad, IdCliente, Estado) INCLUDE (Monto, Vence);
    CREATE INDEX IX_OperacionInusual_Vence
        ON Transacciones.OperacionInusual(IdEntidad, Vence) WHERE Estado = 'Pendiente';
    CREATE UNIQUE INDEX UX_OperacionInusual_Transaccion
        ON Transacciones.OperacionInusual(IdEntidad, IdTransaccion) WHERE IdTransaccion IS NOT NULL;
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Transacciones',
        @level1type=N'TABLE', @level1name=N'OperacionInusual';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Transacciones
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Transacciones.OperacionInusual,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Transacciones.OperacionInusual;');
END;
IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Transacciones')
      AND target_object_id = OBJECT_ID(N'Transacciones.OperacionInusual') AND operation IS NULL
      AND predicate_type_desc IN ('FILTER','BLOCK')) <> 2
    THROW 57954, N'Falta aislamiento de operaciones inusuales.', 1;
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    EXEC(N'GRANT SELECT, INSERT, UPDATE ON Transacciones.OperacionInusual TO multientidad_aplicacion;');

-- Sensibles: cada cambio pasa por la cola PAR-EDITAR. Solo la función se decide por agencia.
INSERT Parametros.Parametro
    (Clave, Modulo, Descripcion, TipoDato, Unidad, ValorMinimo, ValorMaximo, EsSensible, AdmiteAgencia)
SELECT v.Clave, 'Transacciones', v.Descripcion, v.TipoDato, v.Unidad, v.Minimo, v.Maximo, 1, v.Agencia
FROM (VALUES
    ('FUNCION_TRANSACCION_INUSUAL',
     N'Pedir confirmación al cliente en operaciones fuera de su perfil', 'Booleano', NULL, NULL, NULL, 1),
    ('TRX_INUSUAL_MULTIPLO',
     N'Veces el promedio del cliente desde las que una operación es inusual', 'Decimal', 'veces', 1, 1000, 0),
    ('TRX_INUSUAL_VENTANA_DIAS',
     N'Días de historial con que se calcula el perfil del cliente', 'Entero', 'días', 2, 366, 0),
    ('TRX_INUSUAL_MINIMO_HISTORIAL',
     N'Operaciones necesarias para usar el promedio del cliente', 'Entero', 'operaciones', 1, 1000, 0),
    ('TRX_INUSUAL_MONTO_MINIMO',
     N'Límite más bajo de un cliente con historial', 'Decimal', 'USD', 0.01, NULL, 0),
    ('TRX_INUSUAL_MONTO_SIN_HISTORIAL',
     N'Límite de un cliente sin historial suficiente', 'Decimal', 'USD', 0.01, NULL, 0),
    ('TRX_INUSUAL_PLAZO_HORAS',
     N'Horas que tiene el cliente para confirmar la operación', 'Entero', 'horas', 1, 168, 0)
) AS v(Clave, Descripcion, TipoDato, Unidad, Minimo, Maximo, Agencia)
WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro AS p WITH (UPDLOCK, HOLDLOCK)
                  WHERE p.Clave = v.Clave COLLATE Latin1_General_100_BIN2);
COMMIT TRANSACTION;
