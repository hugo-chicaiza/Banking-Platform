-- multientidad: una-vez
SET XACT_ABORT ON;
IF DB_NAME()=N'CooperativaDB' AND SESSION_CONTEXT(N'migration_database') IS NULL
    EXEC sys.sp_set_session_context N'migration_database', N'CooperativaDB';
IF ISNULL(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme el destino de la migración.', 1;
IF COL_LENGTH(N'Clientes.ClienteArchivo', N'IdEntidad') IS NULL
   OR OBJECT_ID(N'Auditoria.EventoPendiente', N'U') IS NULL
   OR NOT EXISTS (
       SELECT 1 FROM sys.security_policies
       WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Clientes') AND is_enabled=1
   )
    THROW 57950, N'Faltan dependencias de Clientes o de la bandeja de auditoría.', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Clientes.FinalidadConsentimiento', N'U') IS NULL
BEGIN
    CREATE TABLE Clientes.FinalidadConsentimiento (
        Codigo varchar(32) NOT NULL,
        VersionAviso int NOT NULL,
        Aviso nvarchar(1000) NOT NULL,
        BaseLegal varchar(24) NOT NULL,
        Vigente bit NOT NULL,
        CONSTRAINT PK_FinalidadConsentimiento PRIMARY KEY (Codigo, VersionAviso),
        CONSTRAINT CK_FinalidadConsentimiento_Version CHECK (VersionAviso > 0)
    );
    CREATE UNIQUE INDEX UX_FinalidadConsentimiento_Vigente
        ON Clientes.FinalidadConsentimiento(Codigo) WHERE Vigente=1;
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común',
        @level0type=N'SCHEMA', @level0name=N'Clientes',
        @level1type=N'TABLE', @level1name=N'FinalidadConsentimiento';
END;

IF OBJECT_ID(N'Clientes.ConsentimientoFinalidad', N'U') IS NULL
BEGIN
    CREATE TABLE Clientes.ConsentimientoFinalidad (
        IdEntidad smallint NOT NULL CONSTRAINT DF_ConsentimientoFinalidad_IdEntidad
            DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdConsentimiento bigint IDENTITY(1,1) NOT NULL,
        IdCliente int NOT NULL,
        Finalidad varchar(32) NOT NULL,
        VersionAviso int NOT NULL,
        Canal varchar(16) NOT NULL,
        IdArchivo bigint NOT NULL,
        IdVersionRepresentacion int NULL,
        IdFirmante int NULL,
        OtorgadoUTC datetime2(3) NOT NULL CONSTRAINT DF_ConsentimientoFinalidad_Fecha DEFAULT SYSUTCDATETIME(),
        OtorgadoPor int NOT NULL,
        RevocadoUTC datetime2(3) NULL,
        RevocadoPor int NULL,
        CONSTRAINT PK_ConsentimientoFinalidad PRIMARY KEY (IdEntidad, IdConsentimiento),
        CONSTRAINT UQ_ConsentimientoFinalidad_Consulta UNIQUE
            (IdEntidad, IdConsentimiento, IdCliente, Finalidad, VersionAviso),
        CONSTRAINT UQ_ConsentimientoFinalidad_Evidencia UNIQUE (IdEntidad, IdArchivo),
        CONSTRAINT FK_ConsentimientoFinalidad_Archivo FOREIGN KEY (IdEntidad, IdArchivo)
            REFERENCES Clientes.ClienteArchivo(IdEntidad, IdArchivo),
        CONSTRAINT FK_ConsentimientoFinalidad_Cliente FOREIGN KEY (IdCliente, IdEntidad)
            REFERENCES Clientes.Cliente(IdCliente, IdEntidad),
        CONSTRAINT FK_ConsentimientoFinalidad_Aviso FOREIGN KEY (Finalidad, VersionAviso)
            REFERENCES Clientes.FinalidadConsentimiento(Codigo, VersionAviso),
        CONSTRAINT FK_ConsentimientoFinalidad_Firmante FOREIGN KEY (IdFirmante, IdEntidad)
            REFERENCES Clientes.Cliente(IdCliente, IdEntidad),
        CONSTRAINT CK_ConsentimientoFinalidad_Firma CHECK (
            (IdVersionRepresentacion IS NULL AND IdFirmante IS NULL) OR
            (IdVersionRepresentacion IS NOT NULL AND IdFirmante IS NOT NULL)
        ),
        CONSTRAINT CK_ConsentimientoFinalidad_Revocacion CHECK (
            (RevocadoUTC IS NULL AND RevocadoPor IS NULL) OR
            (RevocadoUTC IS NOT NULL AND RevocadoPor IS NOT NULL AND RevocadoUTC>=OtorgadoUTC)
        )
    );
    CREATE UNIQUE INDEX UX_ConsentimientoFinalidad_Vigente
        ON Clientes.ConsentimientoFinalidad(IdEntidad, IdCliente, Finalidad) WHERE RevocadoUTC IS NULL;
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Clientes',
        @level1type=N'TABLE', @level1name=N'ConsentimientoFinalidad';
END;

IF OBJECT_ID(N'Clientes.ConsultaExterna', N'U') IS NULL
BEGIN
    CREATE TABLE Clientes.ConsultaExterna (
        IdEntidad smallint NOT NULL CONSTRAINT DF_ConsultaExterna_IdEntidad
            DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdConsulta bigint IDENTITY(1,1) NOT NULL,
        IdCliente int NOT NULL,
        IdConsentimiento bigint NOT NULL,
        Finalidad varchar(32) NOT NULL,
        VersionAviso int NOT NULL,
        BaseLegal varchar(24) NOT NULL,
        Motivo varchar(32) NOT NULL,
        Resultado varchar(24) NOT NULL,
        Actor int NOT NULL,
        IdTrace varchar(64) NOT NULL,
        FechaUTC datetime2(3) NOT NULL CONSTRAINT DF_ConsultaExterna_Fecha DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_ConsultaExterna PRIMARY KEY (IdEntidad, IdConsulta),
        CONSTRAINT FK_ConsultaExterna_Consentimiento FOREIGN KEY
            (IdEntidad, IdConsentimiento, IdCliente, Finalidad, VersionAviso)
            REFERENCES Clientes.ConsentimientoFinalidad
                (IdEntidad, IdConsentimiento, IdCliente, Finalidad, VersionAviso),
        CONSTRAINT CK_ConsultaExterna_Motivo CHECK (Motivo IN ('ALTA_CLIENTE','ACTUALIZACION_FICHA')),
        CONSTRAINT CK_ConsultaExterna_Resultado CHECK (
            Resultado IN ('ENCONTRADO','NO_ENCONTRADO','NO_DISPONIBLE','ACTIVO','SUSPENDIDO','CANCELADO')
        )
    );
    CREATE INDEX IX_ConsultaExterna_Ficha ON Clientes.ConsultaExterna(IdEntidad, IdCliente, IdConsulta DESC);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Clientes',
        @level1type=N'TABLE', @level1name=N'ConsultaExterna';
END;

INSERT Clientes.FinalidadConsentimiento (Codigo, VersionAviso, Aviso, BaseLegal, Vigente)
SELECT semilla.Codigo, 1, semilla.Aviso, 'CONSENTIMIENTO', 1
FROM (VALUES
    ('CONSULTA_IDENTIDAD', N'Autorizo verificar mi identificación para registrar o actualizar mi ficha en este ambiente de demostración. La consulta es simulada y solo conserva el resultado y su trazabilidad. Puedo retirar esta autorización en mi cooperativa.'),
    ('CONSULTA_SRI', N'Autorizo verificar mi inscripción tributaria para registrar o actualizar mi ficha en este ambiente de demostración. La consulta es simulada y solo conserva el estado y su trazabilidad. Puedo retirar esta autorización en mi cooperativa.')
) AS semilla(Codigo, Aviso)
WHERE NOT EXISTS (
    SELECT 1 FROM Clientes.FinalidadConsentimiento f WITH (UPDLOCK,HOLDLOCK)
    WHERE f.Codigo=semilla.Codigo
);

IF NOT EXISTS (SELECT 1 FROM sys.default_constraints d JOIN sys.columns c
       ON c.object_id=d.parent_object_id AND c.column_id=d.parent_column_id
       WHERE c.object_id=OBJECT_ID(N'Clientes.ConsentimientoFinalidad') AND c.name=N'IdEntidad')
    ALTER TABLE Clientes.ConsentimientoFinalidad ADD CONSTRAINT DF_ConsentimientoFinalidad_IdEntidad
        DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))) FOR IdEntidad;
IF NOT EXISTS (SELECT 1 FROM sys.default_constraints d JOIN sys.columns c
       ON c.object_id=d.parent_object_id AND c.column_id=d.parent_column_id
       WHERE c.object_id=OBJECT_ID(N'Clientes.ConsultaExterna') AND c.name=N'IdEntidad')
    ALTER TABLE Clientes.ConsultaExterna ADD CONSTRAINT DF_ConsultaExterna_IdEntidad
        DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))) FOR IdEntidad;

IF NOT EXISTS (SELECT 1 FROM sys.security_predicates
               WHERE target_object_id=OBJECT_ID(N'Clientes.ConsentimientoFinalidad'))
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Clientes.ConsentimientoFinalidad,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Clientes.ConsentimientoFinalidad;');
IF NOT EXISTS (SELECT 1 FROM sys.security_predicates
               WHERE target_object_id=OBJECT_ID(N'Clientes.ConsultaExterna'))
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Clientes.ConsultaExterna,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Clientes.ConsultaExterna;');
IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE target_object_id IN (OBJECT_ID(N'Clientes.ConsentimientoFinalidad'),
                               OBJECT_ID(N'Clientes.ConsultaExterna'))
      AND object_id=OBJECT_ID(N'Aislamiento.Entidad_Clientes')
      AND operation IS NULL AND predicate_type_desc IN ('FILTER','BLOCK'))<>4
    THROW 57950, N'Predicados de aislamiento incompatibles.', 1;

IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
BEGIN
    GRANT SELECT ON Clientes.FinalidadConsentimiento TO multientidad_aplicacion;
    GRANT SELECT, INSERT ON Clientes.ConsentimientoFinalidad TO multientidad_aplicacion;
    GRANT UPDATE (RevocadoUTC, RevocadoPor) ON Clientes.ConsentimientoFinalidad TO multientidad_aplicacion;
    GRANT SELECT, INSERT ON Clientes.ConsultaExterna TO multientidad_aplicacion;
END;
COMMIT TRANSACTION;
