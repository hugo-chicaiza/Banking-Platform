-- multientidad: una-vez
/* GOB-I01: expediente, declaraciones, parentescos y antiguedad del estatuto. Repetible.
   No se siembran datos. Reversion: .down.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58295, N'Confirme CooperativaDB como destino.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Organizacion') AND is_enabled=1)
    THROW 58296, N'Se requiere la politica de aislamiento activa de Organizacion.', 1;
IF OBJECT_ID(N'Organizacion.MiembroGobierno', N'U') IS NULL
   OR OBJECT_ID(N'Organizacion.IntegranteComite', N'U') IS NULL
    THROW 58297, N'Faltan las tablas de gobierno y de comites.', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF COL_LENGTH(N'Organizacion.OrganoGobierno', N'AntiguedadMinimaAnios') IS NULL
    ALTER TABLE Organizacion.OrganoGobierno ADD AntiguedadMinimaAnios tinyint NULL
        CONSTRAINT CK_OrganoGobierno_Antiguedad CHECK (AntiguedadMinimaAnios <= 20);

IF OBJECT_ID(N'Organizacion.DocumentoGobierno', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.DocumentoGobierno (
        IdEntidad smallint NOT NULL CONSTRAINT DF_DocumentoGobierno_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdDocumento int IDENTITY NOT NULL,
        IdMiembro int NULL,
        IdIntegrante int NULL,
        Clase varchar(30) NOT NULL,
        ClaveAlmacenamiento varchar(200) NOT NULL,
        NombreOriginal nvarchar(150) NOT NULL,
        TipoContenido varchar(30) NOT NULL,
        TamanoBytes int NOT NULL,
        HashSha256 binary(32) NOT NULL,
        Fecha date NOT NULL,
        Horas smallint NULL,
        Nivel varchar(10) NULL,
        Afin bit NULL,
        RegistradoPor int NOT NULL,
        FechaCreacionUTC datetime2(0) NOT NULL
            CONSTRAINT DF_DocumentoGobierno_Creacion DEFAULT SYSUTCDATETIME(),
        Version int NOT NULL CONSTRAINT DF_DocumentoGobierno_Version DEFAULT (1),
        FechaAnulacionUTC datetime2(0) NULL,
        MotivoAnulacion nvarchar(300) NULL,
        AnuladoPor int NULL,
        CONSTRAINT CK_DocumentoGobierno_Anulacion CHECK
            (FechaAnulacionUTC IS NULL AND MotivoAnulacion IS NULL AND AnuladoPor IS NULL
             OR FechaAnulacionUTC IS NOT NULL AND MotivoAnulacion IS NOT NULL
                AND AnuladoPor IS NOT NULL),
        CONSTRAINT PK_DocumentoGobierno PRIMARY KEY (IdEntidad, IdDocumento),
        CONSTRAINT CK_DocumentoGobierno_Clase CHECK (Clase IN
            ('Titulo','Capacitacion','CertificadoAlDia','DeclaracionJuramentada','Formulario',
             'Ficha','Convocatoria','ActaEleccion','ActaDirectivos','AutorizacionSeps','Otro')),
        CONSTRAINT CK_DocumentoGobierno_Horas CHECK
            (Clase='Capacitacion' AND Horas IS NOT NULL AND Horas BETWEEN 1 AND 2000
             OR Clase<>'Capacitacion' AND Horas IS NULL),
        CONSTRAINT CK_DocumentoGobierno_Titulo CHECK
            (Clase='Titulo' AND Nivel IS NOT NULL AND Nivel IN ('Tercer','Cuarto')
                AND Afin IS NOT NULL
             OR Clase<>'Titulo' AND Nivel IS NULL AND Afin IS NULL),
        CONSTRAINT FK_DocumentoGobierno_Miembro FOREIGN KEY (IdEntidad, IdMiembro)
            REFERENCES Organizacion.MiembroGobierno (IdEntidad, IdMiembro),
        CONSTRAINT FK_DocumentoGobierno_Integrante FOREIGN KEY (IdEntidad, IdIntegrante)
            REFERENCES Organizacion.IntegranteComite (IdEntidad, IdIntegrante),
        CONSTRAINT CK_DocumentoGobierno_Persona CHECK
            (IdMiembro IS NULL AND IdIntegrante IS NOT NULL
             OR IdMiembro IS NOT NULL AND IdIntegrante IS NULL)
    );
    CREATE INDEX IX_DocumentoGobierno_Clave ON Organizacion.DocumentoGobierno
        (ClaveAlmacenamiento);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion',
        @level1type=N'TABLE', @level1name=N'DocumentoGobierno';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.DocumentoGobierno,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.DocumentoGobierno;');
END;

IF OBJECT_ID(N'Organizacion.DeclaracionGobierno', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.DeclaracionGobierno (
        IdEntidad smallint NOT NULL CONSTRAINT DF_DeclaracionGobierno_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdDeclaracion int IDENTITY NOT NULL,
        IdMiembro int NULL,
        IdIntegrante int NULL,
        Fecha date NOT NULL,
        Motivo varchar(15) NOT NULL,
        RegistradoPor int NOT NULL,
        FechaCreacionUTC datetime2(0) NOT NULL
            CONSTRAINT DF_DeclaracionGobierno_Creacion DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_DeclaracionGobierno PRIMARY KEY (IdEntidad, IdDeclaracion),
        CONSTRAINT CK_DeclaracionGobierno_Motivo CHECK
            (Motivo IN ('Alta','Semestral','Sobreviniente')),
        CONSTRAINT FK_DeclaracionGobierno_Miembro FOREIGN KEY (IdEntidad, IdMiembro)
            REFERENCES Organizacion.MiembroGobierno (IdEntidad, IdMiembro),
        CONSTRAINT FK_DeclaracionGobierno_Integrante FOREIGN KEY (IdEntidad, IdIntegrante)
            REFERENCES Organizacion.IntegranteComite (IdEntidad, IdIntegrante),
        CONSTRAINT CK_DeclaracionGobierno_Persona CHECK
            (IdMiembro IS NULL AND IdIntegrante IS NOT NULL
             OR IdMiembro IS NOT NULL AND IdIntegrante IS NULL)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion',
        @level1type=N'TABLE', @level1name=N'DeclaracionGobierno';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.DeclaracionGobierno,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.DeclaracionGobierno;');
END;

IF OBJECT_ID(N'Organizacion.ImpedimentoGobierno', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.ImpedimentoGobierno (
        IdEntidad smallint NOT NULL CONSTRAINT DF_ImpedimentoGobierno_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdDeclaracion int NOT NULL,
        Codigo varchar(30) NOT NULL,
        Declarado bit NOT NULL,
        FechaHecho date NULL,
        Gravedad varchar(10) NULL,
        Referencia nvarchar(120) NULL,
        CONSTRAINT PK_ImpedimentoGobierno PRIMARY KEY (IdEntidad, IdDeclaracion, Codigo),
        CONSTRAINT FK_ImpedimentoGobierno_Declaracion FOREIGN KEY (IdEntidad, IdDeclaracion)
            REFERENCES Organizacion.DeclaracionGobierno (IdEntidad, IdDeclaracion),
        CONSTRAINT CK_ImpedimentoGobierno_Gravedad CHECK
            (Gravedad IN ('MuyGrave','Grave','Leve')),
        CONSTRAINT CK_ImpedimentoGobierno_Hecho CHECK
            (Declarado=0 AND FechaHecho IS NULL AND Gravedad IS NULL
             OR Declarado=1 AND (FechaHecho IS NOT NULL OR Codigo IN
                ('ParienteDirectivo','ParienteEmpleado','ConyugeDeDirectivo')))
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion',
        @level1type=N'TABLE', @level1name=N'ImpedimentoGobierno';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.ImpedimentoGobierno,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.ImpedimentoGobierno;');
END;

IF OBJECT_ID(N'Organizacion.ParentescoGobierno', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.ParentescoGobierno (
        IdEntidad smallint NOT NULL CONSTRAINT DF_ParentescoGobierno_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdParentesco int IDENTITY NOT NULL,
        IdMiembroA int NULL,
        IdIntegranteA int NULL,
        IdMiembroB int NULL,
        IdIntegranteB int NULL,
        Vinculo varchar(15) NOT NULL,
        Grado tinyint NULL,
        ReferenciaAutorizacion nvarchar(120) NULL,
        RegistradoPor int NOT NULL,
        FechaCreacionUTC datetime2(0) NOT NULL
            CONSTRAINT DF_ParentescoGobierno_Creacion DEFAULT SYSUTCDATETIME(),
        Version int NOT NULL CONSTRAINT DF_ParentescoGobierno_Version DEFAULT (1),
        FechaAnulacionUTC datetime2(0) NULL,
        MotivoAnulacion nvarchar(300) NULL,
        AnuladoPor int NULL,
        CONSTRAINT CK_ParentescoGobierno_Anulacion CHECK
            (FechaAnulacionUTC IS NULL AND MotivoAnulacion IS NULL AND AnuladoPor IS NULL
             OR FechaAnulacionUTC IS NOT NULL AND MotivoAnulacion IS NOT NULL
                AND AnuladoPor IS NOT NULL),
        CONSTRAINT PK_ParentescoGobierno PRIMARY KEY (IdEntidad, IdParentesco),
        CONSTRAINT CK_ParentescoGobierno_Vinculo CHECK
            (Vinculo IN ('Consanguinidad','Afinidad') AND Grado IS NOT NULL
                AND Grado BETWEEN 1 AND 10
             OR Vinculo IN ('Conyuge','Conviviente') AND Grado IS NULL),
        CONSTRAINT FK_ParentescoGobierno_MiembroA FOREIGN KEY (IdEntidad, IdMiembroA)
            REFERENCES Organizacion.MiembroGobierno (IdEntidad, IdMiembro),
        CONSTRAINT FK_ParentescoGobierno_IntegranteA FOREIGN KEY (IdEntidad, IdIntegranteA)
            REFERENCES Organizacion.IntegranteComite (IdEntidad, IdIntegrante),
        CONSTRAINT CK_ParentescoGobierno_PersonaA CHECK
            (IdMiembroA IS NULL AND IdIntegranteA IS NOT NULL
             OR IdMiembroA IS NOT NULL AND IdIntegranteA IS NULL),
        CONSTRAINT FK_ParentescoGobierno_MiembroB FOREIGN KEY (IdEntidad, IdMiembroB)
            REFERENCES Organizacion.MiembroGobierno (IdEntidad, IdMiembro),
        CONSTRAINT FK_ParentescoGobierno_IntegranteB FOREIGN KEY (IdEntidad, IdIntegranteB)
            REFERENCES Organizacion.IntegranteComite (IdEntidad, IdIntegrante),
        CONSTRAINT CK_ParentescoGobierno_PersonaB CHECK
            (IdMiembroB IS NULL AND IdIntegranteB IS NOT NULL
             OR IdMiembroB IS NOT NULL AND IdIntegranteB IS NULL)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion',
        @level1type=N'TABLE', @level1name=N'ParentescoGobierno';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.ParentescoGobierno,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.ParentescoGobierno;');
END;

IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Organizacion') AND operation IS NULL
      AND target_object_id IN (OBJECT_ID(N'Organizacion.DocumentoGobierno'),
          OBJECT_ID(N'Organizacion.DeclaracionGobierno'),
          OBJECT_ID(N'Organizacion.ImpedimentoGobierno'),
          OBJECT_ID(N'Organizacion.ParentescoGobierno'))
      AND predicate_type_desc IN ('FILTER','BLOCK')) <> 8
    THROW 58298, N'Falta el aislamiento de las tablas del expediente.', 1;

-- Sin DELETE: un papel o un parentesco se anula; una declaracion se sustituye por otra
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
BEGIN
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Organizacion.DocumentoGobierno TO multientidad_aplicacion;
    GRANT SELECT, INSERT ON OBJECT::Organizacion.DeclaracionGobierno TO multientidad_aplicacion;
    GRANT SELECT, INSERT ON OBJECT::Organizacion.ImpedimentoGobierno TO multientidad_aplicacion;
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Organizacion.ParentescoGobierno TO multientidad_aplicacion;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
