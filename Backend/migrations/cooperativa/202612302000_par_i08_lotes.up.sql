-- multientidad: una-vez
/* PAR-I08.1 (#889) · Definiciones de archivo, programación, lotes y sus filas.
   Están en CooperativaDB para que aplicar una fila y marcarla aplicada sean una sola
   transacción: la huella única impide aplicarla dos veces. No se borran filas. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Aislamiento.fn_Filtro') IS NULL OR OBJECT_ID(N'Aislamiento.fn_Bloqueo') IS NULL
    THROW 57953, N'Se requieren las funciones de aislamiento por entidad.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF SCHEMA_ID(N'Sistema') IS NULL
    EXEC(N'CREATE SCHEMA Sistema AUTHORIZATION dbo;');

IF OBJECT_ID(N'Sistema.ArchivoDefinicion', N'U') IS NULL
BEGIN
    CREATE TABLE Sistema.ArchivoDefinicion (
        IdEntidad smallint NOT NULL CONSTRAINT DF_ArchivoDefinicion_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdDefinicion int IDENTITY(1,1) NOT NULL,
        Codigo varchar(48) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Nombre nvarchar(100) NOT NULL,
        Proceso varchar(40) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Sentido varchar(8) NOT NULL,
        Formato varchar(5) NOT NULL,
        Columnas nvarchar(max) NOT NULL,
        TotalesControl nvarchar(max) NULL,
        Activa bit NOT NULL CONSTRAINT DF_ArchivoDefinicion_Activa DEFAULT (1),
        CreadoPor int NOT NULL,
        CreadoEnUtc datetime2(3) NOT NULL
            CONSTRAINT DF_ArchivoDefinicion_Creado DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_ArchivoDefinicion PRIMARY KEY (IdEntidad, IdDefinicion),
        CONSTRAINT UQ_ArchivoDefinicion_Codigo UNIQUE (IdEntidad, Codigo),
        CONSTRAINT CK_ArchivoDefinicion_Contenido
            CHECK (LEN(Codigo) > 0 AND LEN(TRIM(Nombre)) > 0 AND LEN(Proceso) > 0),
        CONSTRAINT CK_ArchivoDefinicion_Sentido CHECK (Sentido IN ('IMPORTAR', 'EXPORTAR')),
        CONSTRAINT CK_ArchivoDefinicion_Formato CHECK (Formato IN ('EXCEL', 'XML', 'JSON')),
        CONSTRAINT CK_ArchivoDefinicion_Json CHECK (
            ISJSON(Columnas) = 1 AND (TotalesControl IS NULL OR ISJSON(TotalesControl) = 1))
    );

    CREATE TABLE Sistema.ArchivoProgramacion (
        IdEntidad smallint NOT NULL CONSTRAINT DF_ArchivoProgramacion_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdProgramacion int IDENTITY(1,1) NOT NULL,
        IdDefinicion int NOT NULL,
        CadaMinutos int NULL,
        HoraDiaria time(0) NULL,
        Destino varchar(10) NOT NULL CONSTRAINT DF_ArchivoProgramacion_Destino DEFAULT 'SIMULADO',
        IdUsuarioResponsable int NOT NULL,
        Activa bit NOT NULL CONSTRAINT DF_ArchivoProgramacion_Activa DEFAULT (1),
        UltimaEjecucionUtc datetime2(3) NULL,
        CONSTRAINT PK_ArchivoProgramacion PRIMARY KEY (IdEntidad, IdProgramacion),
        CONSTRAINT FK_ArchivoProgramacion_Definicion FOREIGN KEY (IdEntidad, IdDefinicion)
            REFERENCES Sistema.ArchivoDefinicion(IdEntidad, IdDefinicion),
        -- Intervalo o hora diaria de Ecuador, no ambos
        CONSTRAINT CK_ArchivoProgramacion_Cadencia CHECK (
            (CadaMinutos IS NOT NULL AND HoraDiaria IS NULL AND CadaMinutos >= 1)
            OR (CadaMinutos IS NULL AND HoraDiaria IS NOT NULL)),
        CONSTRAINT CK_ArchivoProgramacion_Destino CHECK (Destino = 'SIMULADO')
    );

    CREATE TABLE Sistema.Lote (
        IdEntidad smallint NOT NULL CONSTRAINT DF_Lote_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdLote bigint IDENTITY(1,1) NOT NULL,
        IdDefinicion int NOT NULL,
        NombreArchivo nvarchar(260) NOT NULL,
        Huella binary(32) NOT NULL,
        Estado varchar(12) NOT NULL CONSTRAINT DF_Lote_Estado DEFAULT 'RECIBIDO',
        TotalFilas int NOT NULL CONSTRAINT DF_Lote_Total DEFAULT (0),
        Aplicadas int NOT NULL CONSTRAINT DF_Lote_Aplicadas DEFAULT (0),
        Rechazadas int NOT NULL CONSTRAINT DF_Lote_Rechazadas DEFAULT (0),
        TotalesDeclarados nvarchar(max) NULL,
        TotalesCalculados nvarchar(max) NULL,
        Causa nvarchar(500) NULL,
        CreadoPor int NOT NULL,
        CreadoEnUtc datetime2(3) NOT NULL CONSTRAINT DF_Lote_Creado DEFAULT SYSUTCDATETIME(),
        ProcesadoEnUtc datetime2(3) NULL,
        CONSTRAINT PK_Lote PRIMARY KEY (IdEntidad, IdLote),
        CONSTRAINT UQ_Lote_Definicion UNIQUE (IdEntidad, IdLote, IdDefinicion),
        CONSTRAINT FK_Lote_Definicion FOREIGN KEY (IdEntidad, IdDefinicion)
            REFERENCES Sistema.ArchivoDefinicion(IdEntidad, IdDefinicion),
        CONSTRAINT CK_Lote_Estado CHECK (
            Estado IN ('RECIBIDO', 'PROCESANDO', 'PROCESADO', 'CON_RECHAZOS', 'FALLIDO')),
        CONSTRAINT CK_Lote_Conteos CHECK (
            TotalFilas >= 0 AND Aplicadas >= 0 AND Rechazadas >= 0
            AND Aplicadas + Rechazadas <= TotalFilas),
        CONSTRAINT CK_Lote_Json CHECK (
            (TotalesDeclarados IS NULL OR ISJSON(TotalesDeclarados) = 1)
            AND (TotalesCalculados IS NULL OR ISJSON(TotalesCalculados) = 1))
    );
    CREATE INDEX IX_Lote_Huella ON Sistema.Lote(IdEntidad, IdDefinicion, Huella);

    CREATE TABLE Sistema.LoteFila (
        IdEntidad smallint NOT NULL CONSTRAINT DF_LoteFila_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdLote bigint NOT NULL,
        IdDefinicion int NOT NULL,
        NumeroFila int NOT NULL,
        Huella binary(32) NOT NULL,
        Datos nvarchar(max) NOT NULL,
        Estado varchar(10) NOT NULL CONSTRAINT DF_LoteFila_Estado DEFAULT 'PENDIENTE',
        Motivo nvarchar(500) NULL,
        Referencia varchar(96) NULL,
        Intentos smallint NOT NULL CONSTRAINT DF_LoteFila_Intentos DEFAULT (0),
        CONSTRAINT PK_LoteFila PRIMARY KEY (IdEntidad, IdLote, NumeroFila),
        CONSTRAINT FK_LoteFila_Lote FOREIGN KEY (IdEntidad, IdLote, IdDefinicion)
            REFERENCES Sistema.Lote(IdEntidad, IdLote, IdDefinicion),
        CONSTRAINT CK_LoteFila_Numero CHECK (NumeroFila >= 1),
        CONSTRAINT CK_LoteFila_Estado CHECK (Estado IN ('PENDIENTE', 'APLICADA', 'RECHAZADA')),
        CONSTRAINT CK_LoteFila_Motivo CHECK (Estado <> 'RECHAZADA' OR LEN(TRIM(Motivo)) > 0),
        CONSTRAINT CK_LoteFila_Json CHECK (ISJSON(Datos) = 1)
    );
    -- Una fila ya aplicada de una definición no se aplica otra vez, venga en el lote que venga
    CREATE UNIQUE INDEX UX_LoteFila_Aplicada ON Sistema.LoteFila(IdEntidad, IdDefinicion, Huella)
        WHERE Estado = 'APLICADA';
    CREATE INDEX IX_LoteFila_Estado ON Sistema.LoteFila(IdEntidad, IdLote, Estado);

    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Sistema', @level1type=N'TABLE', @level1name=N'ArchivoDefinicion';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Sistema', @level1type=N'TABLE', @level1name=N'ArchivoProgramacion';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Sistema', @level1type=N'TABLE', @level1name=N'Lote';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Sistema', @level1type=N'TABLE', @level1name=N'LoteFila';

    EXEC(N'CREATE SECURITY POLICY Aislamiento.Entidad_Sistema
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Sistema.ArchivoDefinicion,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Sistema.ArchivoDefinicion,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Sistema.ArchivoProgramacion,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Sistema.ArchivoProgramacion,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Sistema.Lote,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Sistema.Lote,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Sistema.LoteFila,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Sistema.LoteFila
        WITH (STATE = ON, SCHEMABINDING = ON);');

    EXEC(N'GRANT SELECT, INSERT, UPDATE ON Sistema.ArchivoDefinicion TO multientidad_aplicacion;
           GRANT SELECT, INSERT, UPDATE ON Sistema.ArchivoProgramacion TO multientidad_aplicacion;
           GRANT SELECT, INSERT, UPDATE ON Sistema.Lote TO multientidad_aplicacion;
           GRANT SELECT, INSERT, UPDATE ON Sistema.LoteFila TO multientidad_aplicacion;');
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
