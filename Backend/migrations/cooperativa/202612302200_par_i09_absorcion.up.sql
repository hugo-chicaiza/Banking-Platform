-- multientidad: una-vez
/* PAR-I09.1 (#894) · Absorción de otra entidad: equivalencias de catálogos, números
   anteriores de cliente y cuenta, y cuadre de saldos. La entidad destino es IdEntidad. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Aislamiento.Entidad_Sistema') IS NULL
    THROW 57953, N'Se requiere la migracion de archivos por lotes (PAR-I08).', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Sistema.Absorcion', N'U') IS NULL
BEGIN
    CREATE TABLE Sistema.Absorcion (
        IdEntidad smallint NOT NULL CONSTRAINT DF_Absorcion_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdAbsorcion int IDENTITY(1,1) NOT NULL,
        CodigoOrigen varchar(20) COLLATE Latin1_General_100_BIN2 NOT NULL,
        NombreOrigen nvarchar(150) NOT NULL,
        FechaCorte date NOT NULL,
        Estado varchar(10) NOT NULL CONSTRAINT DF_Absorcion_Estado DEFAULT 'BORRADOR',
        CreadoPor int NOT NULL,
        CreadoEnUtc datetime2(3) NOT NULL CONSTRAINT DF_Absorcion_Creado DEFAULT SYSUTCDATETIME(),
        ConfirmadoPor int NULL,
        ConfirmadoEnUtc datetime2(3) NULL,
        CONSTRAINT PK_Absorcion PRIMARY KEY (IdEntidad, IdAbsorcion),
        CONSTRAINT UQ_Absorcion_Origen UNIQUE (IdEntidad, IdAbsorcion, CodigoOrigen),
        CONSTRAINT CK_Absorcion_Contenido
            CHECK (LEN(CodigoOrigen) > 0 AND LEN(TRIM(NombreOrigen)) > 0),
        CONSTRAINT CK_Absorcion_Estado
            CHECK (Estado IN ('BORRADOR', 'SIMULADA', 'CONFIRMADA', 'ANULADA')),
        CONSTRAINT CK_Absorcion_Confirmacion CHECK (
            (Estado = 'CONFIRMADA' AND ConfirmadoPor IS NOT NULL AND ConfirmadoEnUtc IS NOT NULL)
            OR (Estado <> 'CONFIRMADA' AND ConfirmadoPor IS NULL AND ConfirmadoEnUtc IS NULL))
    );

    CREATE TABLE Sistema.AbsorcionEquivalencia (
        IdEntidad smallint NOT NULL CONSTRAINT DF_AbsorcionEquivalencia_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdAbsorcion int NOT NULL,
        Catalogo varchar(40) COLLATE Latin1_General_100_BIN2 NOT NULL,
        CodigoOrigen nvarchar(60) NOT NULL,
        CodigoDestino nvarchar(60) NOT NULL,
        CONSTRAINT PK_AbsorcionEquivalencia
            PRIMARY KEY (IdEntidad, IdAbsorcion, Catalogo, CodigoOrigen),
        CONSTRAINT FK_AbsorcionEquivalencia_Absorcion FOREIGN KEY (IdEntidad, IdAbsorcion)
            REFERENCES Sistema.Absorcion(IdEntidad, IdAbsorcion),
        CONSTRAINT CK_AbsorcionEquivalencia_Contenido CHECK (
            LEN(Catalogo) > 0 AND LEN(CodigoOrigen) > 0 AND LEN(CodigoDestino) > 0)
    );

    CREATE TABLE Sistema.AbsorcionNumero (
        IdEntidad smallint NOT NULL CONSTRAINT DF_AbsorcionNumero_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdAbsorcion int NOT NULL,
        CodigoOrigen varchar(20) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Tipo varchar(7) NOT NULL,
        NumeroAnterior varchar(40) COLLATE Latin1_General_100_BIN2 NOT NULL,
        IdCliente int NOT NULL,
        IdCuenta int NULL,
        CONSTRAINT PK_AbsorcionNumero PRIMARY KEY (IdEntidad, CodigoOrigen, Tipo, NumeroAnterior),
        CONSTRAINT FK_AbsorcionNumero_Absorcion FOREIGN KEY (IdEntidad, IdAbsorcion, CodigoOrigen)
            REFERENCES Sistema.Absorcion(IdEntidad, IdAbsorcion, CodigoOrigen),
        CONSTRAINT FK_AbsorcionNumero_Cliente FOREIGN KEY (IdCliente, IdEntidad)
            REFERENCES Clientes.Cliente(IdCliente, IdEntidad),
        -- La cuenta es de ese cliente
        CONSTRAINT FK_AbsorcionNumero_Cuenta FOREIGN KEY (IdEntidad, IdCuenta, IdCliente)
            REFERENCES Cuentas.Cuenta(IdEntidad, IdCuenta, IdCliente),
        CONSTRAINT CK_AbsorcionNumero_Tipo CHECK (
            (Tipo = 'CLIENTE' AND IdCuenta IS NULL) OR (Tipo = 'CUENTA' AND IdCuenta IS NOT NULL)),
        CONSTRAINT CK_AbsorcionNumero_Numero CHECK (LEN(NumeroAnterior) > 0)
    );
    CREATE INDEX IX_AbsorcionNumero_Busqueda ON Sistema.AbsorcionNumero(IdEntidad, NumeroAnterior);

    CREATE TABLE Sistema.AbsorcionCuadre (
        IdEntidad smallint NOT NULL CONSTRAINT DF_AbsorcionCuadre_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdAbsorcion int NOT NULL,
        NumeroCuentaAnterior varchar(40) COLLATE Latin1_General_100_BIN2 NOT NULL,
        SaldoOrigen decimal(18,2) NOT NULL,
        SaldoDestino decimal(18,2) NOT NULL,
        Diferencia AS (SaldoDestino - SaldoOrigen) PERSISTED,
        CONSTRAINT PK_AbsorcionCuadre
            PRIMARY KEY (IdEntidad, IdAbsorcion, NumeroCuentaAnterior),
        CONSTRAINT FK_AbsorcionCuadre_Absorcion FOREIGN KEY (IdEntidad, IdAbsorcion)
            REFERENCES Sistema.Absorcion(IdEntidad, IdAbsorcion)
    );

    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Sistema', @level1type=N'TABLE', @level1name=N'Absorcion';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Sistema', @level1type=N'TABLE', @level1name=N'AbsorcionEquivalencia';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Sistema', @level1type=N'TABLE', @level1name=N'AbsorcionNumero';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Sistema', @level1type=N'TABLE', @level1name=N'AbsorcionCuadre';

    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Sistema
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Sistema.Absorcion,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Sistema.Absorcion,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Sistema.AbsorcionEquivalencia,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Sistema.AbsorcionEquivalencia,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Sistema.AbsorcionNumero,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Sistema.AbsorcionNumero,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Sistema.AbsorcionCuadre,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Sistema.AbsorcionCuadre;');

    EXEC(N'GRANT SELECT, INSERT, UPDATE ON Sistema.Absorcion TO multientidad_aplicacion;
           GRANT SELECT, INSERT, UPDATE ON Sistema.AbsorcionEquivalencia TO multientidad_aplicacion;
           GRANT SELECT, INSERT, UPDATE ON Sistema.AbsorcionNumero TO multientidad_aplicacion;
           GRANT SELECT, INSERT, UPDATE ON Sistema.AbsorcionCuadre TO multientidad_aplicacion;');
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
