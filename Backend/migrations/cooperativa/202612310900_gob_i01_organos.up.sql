-- multientidad: una-vez
/* GOB-I01: organos de gobierno, miembros por periodos y dignidades. Repetible. No se
   siembran datos: cada entidad registra los suyos. Reversion: .down.sql. */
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
    THROW 58280, N'Confirme CooperativaDB como destino.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Organizacion') AND is_enabled=1)
    THROW 58281, N'Se requiere la politica de aislamiento activa de Organizacion.', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF OBJECT_ID(N'Organizacion.OrganoGobierno', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.OrganoGobierno (
        IdEntidad smallint NOT NULL CONSTRAINT DF_OrganoGobierno_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdOrgano int IDENTITY NOT NULL,
        Tipo varchar(25) NOT NULL,
        Nombre nvarchar(120) NOT NULL,
        Atribuciones nvarchar(2000) NOT NULL,
        ModalidadAsamblea varchar(15) NULL,
        PrincipalesEstatuto tinyint NOT NULL,
        AniosPeriodo tinyint NOT NULL,
        Estado char(1) NOT NULL CONSTRAINT DF_OrganoGobierno_Estado DEFAULT ('A'),
        Version int NOT NULL CONSTRAINT DF_OrganoGobierno_Version DEFAULT (1),
        RegistradoPor int NOT NULL,
        FechaCreacionUTC datetime2(0) NOT NULL
            CONSTRAINT DF_OrganoGobierno_Creacion DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_OrganoGobierno PRIMARY KEY (IdEntidad, IdOrgano),
        CONSTRAINT CK_OrganoGobierno_Tipo CHECK (Tipo IN
            ('AsambleaGeneral','ConsejoAdministracion','ConsejoVigilancia','Gerencia')),
        CONSTRAINT CK_OrganoGobierno_Modalidad CHECK
            (Tipo='AsambleaGeneral' AND ModalidadAsamblea IS NOT NULL
                AND ModalidadAsamblea IN ('Socios','Representantes')
             OR Tipo<>'AsambleaGeneral' AND ModalidadAsamblea IS NULL),
        CONSTRAINT CK_OrganoGobierno_Principales CHECK (PrincipalesEstatuto BETWEEN 1 AND 100),
        CONSTRAINT CK_OrganoGobierno_Anios CHECK (AniosPeriodo BETWEEN 1 AND 4),
        CONSTRAINT CK_OrganoGobierno_Estado CHECK (Estado IN ('A','I'))
    );
    CREATE UNIQUE INDEX UX_OrganoGobierno_Activo ON Organizacion.OrganoGobierno
        (IdEntidad, Tipo) WHERE Estado='A';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion',
        @level1type=N'TABLE', @level1name=N'OrganoGobierno';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.OrganoGobierno,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.OrganoGobierno;');
END;

IF OBJECT_ID(N'Organizacion.MiembroGobierno', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.MiembroGobierno (
        IdEntidad smallint NOT NULL CONSTRAINT DF_MiembroGobierno_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdMiembro int IDENTITY NOT NULL,
        IdOrgano int NOT NULL,
        IdCliente int NOT NULL,
        Cargo varchar(20) NOT NULL,
        Calidad varchar(10) NOT NULL,
        IdPrincipal int NULL,
        FechaEleccion date NULL,
        FechaRegistro date NULL,
        VigenteDesde date NULL,
        FechaFin date NULL,
        FechaCese date NULL,
        CausaCese varchar(30) NULL,
        DetalleCese nvarchar(300) NULL,
        IdMiembroOrigen int NULL,
        CompletaPeriodo bit NOT NULL CONSTRAINT DF_MiembroGobierno_Completa DEFAULT (0),
        EsHistorico bit NOT NULL CONSTRAINT DF_MiembroGobierno_Historico DEFAULT (0),
        ReferenciaActa nvarchar(120) NULL,
        Version int NOT NULL CONSTRAINT DF_MiembroGobierno_Version DEFAULT (1),
        RegistradoPor int NOT NULL,
        FechaCreacionUTC datetime2(0) NOT NULL
            CONSTRAINT DF_MiembroGobierno_Creacion DEFAULT SYSUTCDATETIME(),
        -- Que registro nacio de este cese: si se anula, este vuelve a quedar abierto
        IdMiembroCierre int NULL,
        FechaAnulacionUTC datetime2(0) NULL,
        MotivoAnulacion nvarchar(300) NULL,
        AnuladoPor int NULL,
        CONSTRAINT PK_MiembroGobierno PRIMARY KEY (IdEntidad, IdMiembro),
        CONSTRAINT FK_MiembroGobierno_Organo FOREIGN KEY (IdEntidad, IdOrgano)
            REFERENCES Organizacion.OrganoGobierno (IdEntidad, IdOrgano),
        CONSTRAINT FK_MiembroGobierno_Cliente FOREIGN KEY (IdCliente, IdEntidad)
            REFERENCES Clientes.Cliente (IdCliente, IdEntidad),
        CONSTRAINT FK_MiembroGobierno_Principal FOREIGN KEY (IdEntidad, IdPrincipal)
            REFERENCES Organizacion.MiembroGobierno (IdEntidad, IdMiembro),
        CONSTRAINT FK_MiembroGobierno_Origen FOREIGN KEY (IdEntidad, IdMiembroOrigen)
            REFERENCES Organizacion.MiembroGobierno (IdEntidad, IdMiembro),
        CONSTRAINT FK_MiembroGobierno_Cierre FOREIGN KEY (IdEntidad, IdMiembroCierre)
            REFERENCES Organizacion.MiembroGobierno (IdEntidad, IdMiembro),
        CONSTRAINT CK_MiembroGobierno_Cierre CHECK
            (IdMiembroCierre IS NULL OR FechaCese IS NOT NULL),
        CONSTRAINT CK_MiembroGobierno_Anulacion CHECK
            (FechaAnulacionUTC IS NULL AND MotivoAnulacion IS NULL AND AnuladoPor IS NULL
             OR FechaAnulacionUTC IS NOT NULL AND MotivoAnulacion IS NOT NULL
                AND AnuladoPor IS NOT NULL),
        CONSTRAINT CK_MiembroGobierno_Cargo CHECK (Cargo IN
            ('Representante','Vocal','Gerente','GerenteSubrogante')),
        CONSTRAINT CK_MiembroGobierno_Calidad CHECK
            (Calidad='Principal' AND IdPrincipal IS NULL
             OR Calidad='Suplente' AND (IdPrincipal IS NOT NULL OR EsHistorico=1)),
        -- Pendiente: sin vigencia. En el cargo: vigente desde su registro, salvo quien asume
        -- por otro, que ejerce desde el cese y puede registrarse despues.
        CONSTRAINT CK_MiembroGobierno_Periodo CHECK
            (VigenteDesde IS NULL AND FechaRegistro IS NULL AND FechaFin IS NULL
                AND EsHistorico=0
             OR VigenteDesde IS NOT NULL AND FechaFin IS NOT NULL
                AND (FechaFin>VigenteDesde OR CompletaPeriodo=1)
                AND (FechaEleccion IS NULL OR FechaEleccion<=VigenteDesde)
                AND (FechaRegistro IS NOT NULL AND FechaRegistro=VigenteDesde
                     OR CompletaPeriodo=1 AND IdMiembroOrigen IS NOT NULL AND EsHistorico=0
                        AND (FechaRegistro IS NULL OR FechaRegistro>VigenteDesde))),
        CONSTRAINT CK_MiembroGobierno_Cese CHECK
            (FechaCese IS NULL AND CausaCese IS NULL AND DetalleCese IS NULL AND EsHistorico=0
             OR FechaCese IS NOT NULL AND (CausaCese IS NOT NULL OR EsHistorico=1)
                AND (VigenteDesde IS NULL OR FechaCese>=VigenteDesde)),
        CONSTRAINT CK_MiembroGobierno_Causa CHECK (CausaCese IN
            ('Renuncia','Fallecimiento','Remocion','InasistenciaInjustificada','FinPeriodo','Otra'))
    );
    CREATE INDEX IX_MiembroGobierno_Cliente ON Organizacion.MiembroGobierno
        (IdEntidad, IdCliente);
    CREATE INDEX IX_MiembroGobierno_Organo ON Organizacion.MiembroGobierno
        (IdEntidad, IdOrgano);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion',
        @level1type=N'TABLE', @level1name=N'MiembroGobierno';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.MiembroGobierno,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.MiembroGobierno;');
END;

IF OBJECT_ID(N'Organizacion.DignidadGobierno', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.DignidadGobierno (
        IdEntidad smallint NOT NULL CONSTRAINT DF_DignidadGobierno_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdDignidad int IDENTITY NOT NULL,
        IdOrgano int NOT NULL,
        IdCliente int NOT NULL,
        IdMiembro int NULL,
        Dignidad varchar(15) NOT NULL,
        Desde date NOT NULL,
        Hasta date NULL,
        ReferenciaResolucion nvarchar(120) NOT NULL,
        FechaCapacitacion date NULL,
        Version int NOT NULL CONSTRAINT DF_DignidadGobierno_Version DEFAULT (1),
        RegistradoPor int NOT NULL,
        FechaCreacionUTC datetime2(0) NOT NULL
            CONSTRAINT DF_DignidadGobierno_Creacion DEFAULT SYSUTCDATETIME(),
        FechaAnulacionUTC datetime2(0) NULL,
        CONSTRAINT PK_DignidadGobierno PRIMARY KEY (IdEntidad, IdDignidad),
        CONSTRAINT FK_DignidadGobierno_Organo FOREIGN KEY (IdEntidad, IdOrgano)
            REFERENCES Organizacion.OrganoGobierno (IdEntidad, IdOrgano),
        CONSTRAINT FK_DignidadGobierno_Cliente FOREIGN KEY (IdCliente, IdEntidad)
            REFERENCES Clientes.Cliente (IdCliente, IdEntidad),
        CONSTRAINT FK_DignidadGobierno_Miembro FOREIGN KEY (IdEntidad, IdMiembro)
            REFERENCES Organizacion.MiembroGobierno (IdEntidad, IdMiembro),
        CONSTRAINT CK_DignidadGobierno_Dignidad CHECK
            (Dignidad IN ('Presidente','Vicepresidente') AND IdMiembro IS NOT NULL
             OR Dignidad='Secretario'),
        CONSTRAINT CK_DignidadGobierno_Rango CHECK (Hasta IS NULL OR Hasta>=Desde)
    );
    CREATE UNIQUE INDEX UX_DignidadGobierno_Vigente ON Organizacion.DignidadGobierno
        (IdEntidad, IdOrgano, Dignidad) WHERE Hasta IS NULL AND FechaAnulacionUTC IS NULL;
    CREATE INDEX IX_DignidadGobierno_Miembro ON Organizacion.DignidadGobierno
        (IdEntidad, IdMiembro);
    CREATE INDEX IX_DignidadGobierno_Cliente ON Organizacion.DignidadGobierno
        (IdEntidad, IdCliente);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion',
        @level1type=N'TABLE', @level1name=N'DignidadGobierno';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.DignidadGobierno,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.DignidadGobierno;');
END;

IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Organizacion') AND operation IS NULL
      AND target_object_id IN (OBJECT_ID(N'Organizacion.OrganoGobierno'),
          OBJECT_ID(N'Organizacion.MiembroGobierno'), OBJECT_ID(N'Organizacion.DignidadGobierno'))
      AND predicate_type_desc IN ('FILTER','BLOCK')) <> 6
    THROW 58282, N'Falta el aislamiento de las tablas de gobierno.', 1;

-- Sin DELETE: un cargo se cierra con su cese
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
BEGIN
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Organizacion.OrganoGobierno TO multientidad_aplicacion;
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Organizacion.MiembroGobierno TO multientidad_aplicacion;
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Organizacion.DignidadGobierno TO multientidad_aplicacion;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
