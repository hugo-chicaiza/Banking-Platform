-- multientidad: una-vez
/* GOB-I01: comites, comisiones y cargos de control. Repetible. No se siembran datos.
   Reversion: .down.sql. */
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
    THROW 58290, N'Confirme CooperativaDB como destino.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Organizacion') AND is_enabled=1)
    THROW 58291, N'Se requiere la politica de aislamiento activa de Organizacion.', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF OBJECT_ID(N'Organizacion.ComiteGobierno', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.ComiteGobierno (
        IdEntidad smallint NOT NULL CONSTRAINT DF_ComiteGobierno_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdComite int IDENTITY NOT NULL,
        Tipo varchar(25) NOT NULL,
        Nombre nvarchar(120) NOT NULL,
        AniosPeriodo tinyint NULL,
        Estado char(1) NOT NULL CONSTRAINT DF_ComiteGobierno_Estado DEFAULT ('A'),
        Version int NOT NULL CONSTRAINT DF_ComiteGobierno_Version DEFAULT (1),
        RegistradoPor int NOT NULL,
        FechaCreacionUTC datetime2(0) NOT NULL
            CONSTRAINT DF_ComiteGobierno_Creacion DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_ComiteGobierno PRIMARY KEY (IdEntidad, IdComite),
        CONSTRAINT CK_ComiteGobierno_Tipo CHECK (Tipo IN
            ('Educacion','Especial','ResolucionConflictos','BuenGobierno','Elecciones',
             'Cumplimiento','Riesgos','Control')),
        CONSTRAINT CK_ComiteGobierno_Anios CHECK (AniosPeriodo BETWEEN 1 AND 4),
        CONSTRAINT CK_ComiteGobierno_Estado CHECK (Estado IN ('A','I'))
    );
    -- Las comisiones especiales pueden ser varias
    CREATE UNIQUE INDEX UX_ComiteGobierno_Activo ON Organizacion.ComiteGobierno
        (IdEntidad, Tipo) WHERE Estado='A' AND Tipo<>'Especial';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion',
        @level1type=N'TABLE', @level1name=N'ComiteGobierno';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.ComiteGobierno,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.ComiteGobierno;');
END;

IF OBJECT_ID(N'Organizacion.ComiteIncompatible', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.ComiteIncompatible (
        IdEntidad smallint NOT NULL CONSTRAINT DF_ComiteIncompatible_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdComite int NOT NULL,
        Cargo varchar(15) NOT NULL,
        CONSTRAINT PK_ComiteIncompatible PRIMARY KEY (IdEntidad, IdComite, Cargo),
        CONSTRAINT FK_ComiteIncompatible_Comite FOREIGN KEY (IdEntidad, IdComite)
            REFERENCES Organizacion.ComiteGobierno (IdEntidad, IdComite),
        CONSTRAINT CK_ComiteIncompatible_Cargo CHECK
            (Cargo IN ('Vocal','Gerente','Representante','Empleado'))
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion',
        @level1type=N'TABLE', @level1name=N'ComiteIncompatible';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.ComiteIncompatible,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.ComiteIncompatible;');
END;

IF OBJECT_ID(N'Organizacion.IntegranteComite', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.IntegranteComite (
        IdEntidad smallint NOT NULL CONSTRAINT DF_IntegranteComite_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdIntegrante int IDENTITY NOT NULL,
        IdComite int NOT NULL,
        -- El usuario esta en SeguridadDB: sin FK, se valida en el servicio
        IdCliente int NULL,
        IdUsuario int NULL,
        Funcion varchar(30) NOT NULL,
        Calidad varchar(10) NOT NULL,
        IdTitular int NULL,
        Puesto varchar(15) NULL,
        Desde date NOT NULL,
        Hasta date NULL,
        FechaCese date NULL,
        MotivoCese nvarchar(300) NULL,
        ReferenciaResolucion nvarchar(120) NOT NULL,
        Version int NOT NULL CONSTRAINT DF_IntegranteComite_Version DEFAULT (1),
        RegistradoPor int NOT NULL,
        FechaCreacionUTC datetime2(0) NOT NULL
            CONSTRAINT DF_IntegranteComite_Creacion DEFAULT SYSUTCDATETIME(),
        FechaAnulacionUTC datetime2(0) NULL,
        MotivoAnulacion nvarchar(300) NULL,
        AnuladoPor int NULL,
        -- Que renovacion cerro esta fila: si se anula, vuelve a quedar abierta
        IdIntegranteCierre int NULL,
        CONSTRAINT PK_IntegranteComite PRIMARY KEY (IdEntidad, IdIntegrante),
        CONSTRAINT FK_IntegranteComite_Comite FOREIGN KEY (IdEntidad, IdComite)
            REFERENCES Organizacion.ComiteGobierno (IdEntidad, IdComite),
        CONSTRAINT FK_IntegranteComite_Cliente FOREIGN KEY (IdCliente, IdEntidad)
            REFERENCES Clientes.Cliente (IdCliente, IdEntidad),
        CONSTRAINT FK_IntegranteComite_Titular FOREIGN KEY (IdEntidad, IdTitular)
            REFERENCES Organizacion.IntegranteComite (IdEntidad, IdIntegrante),
        CONSTRAINT FK_IntegranteComite_Cierre FOREIGN KEY (IdEntidad, IdIntegranteCierre)
            REFERENCES Organizacion.IntegranteComite (IdEntidad, IdIntegrante),
        CONSTRAINT CK_IntegranteComite_Cierre CHECK
            (IdIntegranteCierre IS NULL OR FechaCese IS NOT NULL),
        CONSTRAINT CK_IntegranteComite_Persona CHECK
            (IdCliente IS NULL AND IdUsuario IS NOT NULL
             OR IdCliente IS NOT NULL AND IdUsuario IS NULL),
        CONSTRAINT CK_IntegranteComite_Calidad CHECK
            (Calidad='Titular' AND IdTitular IS NULL
             OR Calidad IN ('Suplente','Delegado') AND IdTitular IS NOT NULL),
        CONSTRAINT CK_IntegranteComite_Delegado CHECK
            (Calidad<>'Delegado' OR Hasta IS NOT NULL),
        CONSTRAINT CK_IntegranteComite_Puesto CHECK (Puesto IN ('Presidente','Secretario')),
        CONSTRAINT CK_IntegranteComite_Rango CHECK
            ((Hasta IS NULL OR Hasta>Desde) AND (FechaCese IS NULL OR FechaCese>=Desde)),
        CONSTRAINT CK_IntegranteComite_Cese CHECK
            (FechaCese IS NULL AND MotivoCese IS NULL
             OR FechaCese IS NOT NULL AND MotivoCese IS NOT NULL),
        CONSTRAINT CK_IntegranteComite_Anulacion CHECK
            (FechaAnulacionUTC IS NULL AND MotivoAnulacion IS NULL AND AnuladoPor IS NULL
             OR FechaAnulacionUTC IS NOT NULL AND MotivoAnulacion IS NOT NULL
                AND AnuladoPor IS NOT NULL)
    );
    CREATE INDEX IX_IntegranteComite_Comite ON Organizacion.IntegranteComite
        (IdEntidad, IdComite);
    CREATE INDEX IX_IntegranteComite_Cliente ON Organizacion.IntegranteComite
        (IdEntidad, IdCliente);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion',
        @level1type=N'TABLE', @level1name=N'IntegranteComite';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.IntegranteComite,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.IntegranteComite;');
END;

IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Organizacion') AND operation IS NULL
      AND target_object_id IN (OBJECT_ID(N'Organizacion.ComiteGobierno'),
          OBJECT_ID(N'Organizacion.ComiteIncompatible'),
          OBJECT_ID(N'Organizacion.IntegranteComite'))
      AND predicate_type_desc IN ('FILTER','BLOCK')) <> 6
    THROW 58292, N'Falta el aislamiento de las tablas de comites.', 1;

-- Sin DELETE: un integrante sale con su cese
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
BEGIN
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Organizacion.ComiteGobierno TO multientidad_aplicacion;
    GRANT SELECT, INSERT ON OBJECT::Organizacion.ComiteIncompatible TO multientidad_aplicacion;
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Organizacion.IntegranteComite TO multientidad_aplicacion;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
