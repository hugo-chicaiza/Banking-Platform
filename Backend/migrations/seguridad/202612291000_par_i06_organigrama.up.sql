-- multientidad: una-vez
/* PAR-I06: unidades, cargos con vigencia, ocupaciones y encargos temporales
   (SeguridadDB). Repetible. Reversion: .down.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58060, N'Confirme SeguridadDB como destino.', 1;
IF COL_LENGTH(N'Organizacion.Usuarios', N'IdEntidad') IS NULL
   OR COL_LENGTH(N'Seguridad.SolicitudAprobacion', N'IdEntidad') IS NULL
    THROW 58060, N'Faltan Organizacion.Usuarios o Seguridad.SolicitudAprobacion con entidad.', 1;

BEGIN TRY
BEGIN TRANSACTION;

/* Clave de apoyo para las FK con entidad, si la fase 3 aun no la dejo */
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes AS i
    WHERE i.object_id = OBJECT_ID(N'Organizacion.Usuarios') AND i.is_unique = 1 AND i.has_filter = 0
      AND (SELECT COUNT(*) FROM sys.index_columns AS k
           WHERE k.object_id = i.object_id AND k.index_id = i.index_id AND k.key_ordinal > 0) = 2
      AND (SELECT COUNT(*) FROM sys.index_columns AS k
           JOIN sys.columns AS c ON c.object_id = k.object_id AND c.column_id = k.column_id
           WHERE k.object_id = i.object_id AND k.index_id = i.index_id AND k.key_ordinal > 0
             AND c.name IN (N'IdEntidad', N'UsuarioID')) = 2)
    CREATE UNIQUE INDEX UQ_Usuarios_EntidadUsuario ON Organizacion.Usuarios(IdEntidad, UsuarioID);

IF OBJECT_ID(N'Organizacion.Unidad', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.Unidad (
        IdEntidad smallint NOT NULL CONSTRAINT DF_Unidad_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdUnidad int IDENTITY NOT NULL,
        Codigo varchar(20) NOT NULL,
        Nombre nvarchar(120) NOT NULL,
        IdUnidadSuperior int NULL,
        Estado char(1) NOT NULL CONSTRAINT DF_Unidad_Estado DEFAULT 'A',
        CONSTRAINT PK_Unidad PRIMARY KEY (IdEntidad, IdUnidad),
        CONSTRAINT UQ_Unidad_Codigo UNIQUE (IdEntidad, Codigo),
        CONSTRAINT FK_Unidad_Superior FOREIGN KEY (IdEntidad, IdUnidadSuperior)
            REFERENCES Organizacion.Unidad(IdEntidad, IdUnidad),
        CONSTRAINT CK_Unidad_Superior CHECK (IdUnidadSuperior <> IdUnidad),
        CONSTRAINT CK_Unidad_Estado CHECK (Estado IN ('A', 'I')),
        CONSTRAINT CK_Unidad_Texto CHECK (LEN(TRIM(Codigo)) > 0 AND LEN(TRIM(Nombre)) > 0),
        INDEX IX_Unidad_Superior (IdEntidad, IdUnidadSuperior)
    );
    CREATE TABLE Organizacion.Cargo (
        IdEntidad smallint NOT NULL CONSTRAINT DF_Cargo_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdCargo int IDENTITY NOT NULL,
        IdUnidad int NOT NULL,
        Codigo varchar(20) NOT NULL,
        Nombre nvarchar(120) NOT NULL,
        Funciones nvarchar(2000) NOT NULL,
        Responsabilidades nvarchar(2000) NOT NULL,
        PerfilRequerido nvarchar(2000) NOT NULL,
        EsCritico bit NOT NULL,
        IdCargoSubrogante int NULL,
        VigenciaDesde date NOT NULL,
        VigenciaHasta date NULL,
        CONSTRAINT PK_Cargo PRIMARY KEY (IdEntidad, IdCargo),
        CONSTRAINT UQ_Cargo_Codigo UNIQUE (IdEntidad, Codigo),
        CONSTRAINT FK_Cargo_Unidad FOREIGN KEY (IdEntidad, IdUnidad)
            REFERENCES Organizacion.Unidad(IdEntidad, IdUnidad),
        CONSTRAINT FK_Cargo_Subrogante FOREIGN KEY (IdEntidad, IdCargoSubrogante)
            REFERENCES Organizacion.Cargo(IdEntidad, IdCargo),
        CONSTRAINT CK_Cargo_Subrogante CHECK (IdCargoSubrogante <> IdCargo),
        CONSTRAINT CK_Cargo_Critico CHECK (EsCritico = 0 OR IdCargoSubrogante IS NOT NULL),
        CONSTRAINT CK_Cargo_Vigencia CHECK (VigenciaHasta >= VigenciaDesde),
        CONSTRAINT CK_Cargo_Texto CHECK (LEN(TRIM(Codigo)) > 0 AND LEN(TRIM(Nombre)) > 0
            AND LEN(TRIM(Funciones)) > 0 AND LEN(TRIM(Responsabilidades)) > 0
            AND LEN(TRIM(PerfilRequerido)) > 0),
        INDEX IX_Cargo_Unidad (IdEntidad, IdUnidad)
    );
    CREATE TABLE Organizacion.Ocupacion (
        IdEntidad smallint NOT NULL CONSTRAINT DF_Ocupacion_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdOcupacion int IDENTITY NOT NULL,
        IdCargo int NOT NULL,
        UsuarioID int NOT NULL,
        Desde date NOT NULL,
        Hasta date NULL,
        CONSTRAINT PK_Ocupacion PRIMARY KEY (IdEntidad, IdOcupacion),
        CONSTRAINT FK_Ocupacion_Cargo FOREIGN KEY (IdEntidad, IdCargo)
            REFERENCES Organizacion.Cargo(IdEntidad, IdCargo),
        CONSTRAINT FK_Ocupacion_Usuario FOREIGN KEY (IdEntidad, UsuarioID)
            REFERENCES Organizacion.Usuarios(IdEntidad, UsuarioID),
        CONSTRAINT CK_Ocupacion_Rango CHECK (Hasta >= Desde),
        INDEX IX_Ocupacion_Persona (IdEntidad, UsuarioID, Desde),
        INDEX IX_Ocupacion_Cargo (IdEntidad, IdCargo)
    );
    CREATE TABLE Organizacion.Encargo (
        IdEntidad smallint NOT NULL CONSTRAINT DF_Encargo_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdEncargo int IDENTITY NOT NULL,
        IdDelegante int NOT NULL,
        IdSustituto int NOT NULL,
        Desde date NOT NULL,
        Hasta date NOT NULL,
        Motivo nvarchar(300) NOT NULL,
        CreadoPor int NOT NULL,
        AprobadoPor int NOT NULL,
        FechaCreacionUTC datetime2(3) NOT NULL CONSTRAINT DF_Encargo_Creacion DEFAULT SYSUTCDATETIME(),
        RevocadoPor int NULL,
        FechaRevocacionUTC datetime2(3) NULL,
        FechaAvisoFinUTC datetime2(3) NULL,
        CONSTRAINT PK_Encargo PRIMARY KEY (IdEntidad, IdEncargo),
        CONSTRAINT FK_Encargo_Delegante FOREIGN KEY (IdEntidad, IdDelegante)
            REFERENCES Organizacion.Usuarios(IdEntidad, UsuarioID),
        CONSTRAINT FK_Encargo_Sustituto FOREIGN KEY (IdEntidad, IdSustituto)
            REFERENCES Organizacion.Usuarios(IdEntidad, UsuarioID),
        CONSTRAINT FK_Encargo_Creador FOREIGN KEY (IdEntidad, CreadoPor)
            REFERENCES Organizacion.Usuarios(IdEntidad, UsuarioID),
        CONSTRAINT FK_Encargo_Aprobador FOREIGN KEY (IdEntidad, AprobadoPor)
            REFERENCES Organizacion.Usuarios(IdEntidad, UsuarioID),
        CONSTRAINT FK_Encargo_Revocador FOREIGN KEY (IdEntidad, RevocadoPor)
            REFERENCES Organizacion.Usuarios(IdEntidad, UsuarioID),
        CONSTRAINT CK_Encargo_Personas CHECK (IdDelegante <> IdSustituto AND CreadoPor <> IdSustituto
            AND AprobadoPor NOT IN (CreadoPor, IdDelegante, IdSustituto)),
        CONSTRAINT CK_Encargo_Rango CHECK (Hasta >= Desde),
        CONSTRAINT CK_Encargo_Motivo CHECK (LEN(TRIM(Motivo)) > 0),
        CONSTRAINT CK_Encargo_Revocacion CHECK (
            (RevocadoPor IS NULL AND FechaRevocacionUTC IS NULL)
            OR (RevocadoPor IS NOT NULL AND FechaRevocacionUTC IS NOT NULL)),
        INDEX IX_Encargo_Delegante (IdEntidad, IdDelegante, Desde),
        INDEX IX_Encargo_Sustituto (IdEntidad, IdSustituto, Desde)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion', @level1type=N'TABLE', @level1name=N'Unidad';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion', @level1type=N'TABLE', @level1name=N'Cargo';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion', @level1type=N'TABLE', @level1name=N'Ocupacion';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion', @level1type=N'TABLE', @level1name=N'Encargo';
END;

/* Los disparadores serializan por entidad: dos altas a la vez no pueden cruzarse */
EXEC(N'CREATE OR ALTER TRIGGER Organizacion.trg_Unidad_SinCiclos ON Organizacion.Unidad AFTER INSERT, UPDATE AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @recurso nvarchar(80) =
        CONCAT(N''PAR-I06:Unidad:'', (SELECT TOP (1) IdEntidad FROM inserted)), @r int;
    IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
    EXEC @r = sys.sp_getapplock @Resource=@recurso, @LockMode=''Exclusive'',
        @LockOwner=''Transaction'', @LockTimeout=10000;
    IF @r < 0 THROW 58065, N''El organigrama esta ocupado.'', 1;
    WITH Ascenso AS (
        SELECT i.IdEntidad, i.IdUnidad AS Origen, i.IdUnidadSuperior AS Padre, 1 AS Nivel
        FROM inserted AS i WHERE i.IdUnidadSuperior IS NOT NULL
        UNION ALL
        SELECT a.IdEntidad, a.Origen, u.IdUnidadSuperior, a.Nivel + 1
        FROM Ascenso AS a
        JOIN Organizacion.Unidad AS u ON u.IdEntidad = a.IdEntidad AND u.IdUnidad = a.Padre
        WHERE a.Padre <> a.Origen AND u.IdUnidadSuperior IS NOT NULL AND a.Nivel < 50
    )
    SELECT @r = COUNT(*) FROM Ascenso WHERE Padre = Origen OR Nivel >= 50;
    IF @r > 0 THROW 58061, N''La jerarquia de unidades no admite ciclos.'', 1;
END');

EXEC(N'CREATE OR ALTER TRIGGER Organizacion.trg_Ocupacion_SinSolape ON Organizacion.Ocupacion AFTER INSERT, UPDATE AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @recurso nvarchar(80) =
        CONCAT(N''PAR-I06:Ocupacion:'', (SELECT TOP (1) IdEntidad FROM inserted)), @r int;
    IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
    EXEC @r = sys.sp_getapplock @Resource=@recurso, @LockMode=''Exclusive'',
        @LockOwner=''Transaction'', @LockTimeout=10000;
    IF @r < 0 THROW 58065, N''El organigrama esta ocupado.'', 1;
    IF EXISTS (SELECT 1 FROM inserted AS i
        JOIN Organizacion.Ocupacion AS o
          ON o.IdEntidad = i.IdEntidad AND o.UsuarioID = i.UsuarioID AND o.IdOcupacion <> i.IdOcupacion
        WHERE o.Desde <= ISNULL(i.Hasta, ''99991231'') AND i.Desde <= ISNULL(o.Hasta, ''99991231''))
        THROW 58062, N''La persona ya ocupa un cargo en ese rango.'', 1;
END');

EXEC(N'CREATE OR ALTER TRIGGER Organizacion.trg_Encargo_SinSolape ON Organizacion.Encargo AFTER INSERT, UPDATE AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @recurso nvarchar(80) =
        CONCAT(N''PAR-I06:Encargo:'', (SELECT TOP (1) IdEntidad FROM inserted)), @r int;
    IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
    EXEC @r = sys.sp_getapplock @Resource=@recurso, @LockMode=''Exclusive'',
        @LockOwner=''Transaction'', @LockTimeout=10000;
    IF @r < 0 THROW 58065, N''El organigrama esta ocupado.'', 1;
    IF EXISTS (SELECT 1 FROM inserted AS i
        JOIN Organizacion.Encargo AS e
          ON e.IdEntidad = i.IdEntidad AND e.IdEncargo <> i.IdEncargo AND e.IdDelegante = i.IdDelegante
        WHERE i.FechaRevocacionUTC IS NULL AND e.FechaRevocacionUTC IS NULL
          AND e.Desde <= i.Hasta AND i.Desde <= e.Hasta)
        THROW 58063, N''El delegante ya tiene un encargo en ese rango.'', 1;
    IF EXISTS (SELECT 1 FROM inserted AS i
        JOIN Organizacion.Encargo AS e
          ON e.IdEntidad = i.IdEntidad AND e.IdEncargo <> i.IdEncargo
         AND (e.IdDelegante = i.IdSustituto OR e.IdSustituto = i.IdDelegante)
        WHERE i.FechaRevocacionUTC IS NULL AND e.FechaRevocacionUTC IS NULL
          AND e.Desde <= i.Hasta AND i.Desde <= e.Hasta)
        THROW 58064, N''Un ausente no puede reemplazar ni encadenar encargos.'', 1;
END');

/* La aprobacion hecha por reemplazo deja constancia del encargo */
IF COL_LENGTH(N'Seguridad.SolicitudAprobacion', N'IdEncargo') IS NULL
    ALTER TABLE Seguridad.SolicitudAprobacion ADD IdEncargo int NULL;
IF OBJECT_ID(N'Seguridad.FK_SolicitudAprobacion_Encargo', N'F') IS NULL
    EXEC(N'ALTER TABLE Seguridad.SolicitudAprobacion ADD CONSTRAINT FK_SolicitudAprobacion_Encargo
        FOREIGN KEY (IdEntidad, IdEncargo) REFERENCES Organizacion.Encargo(IdEntidad, IdEncargo);');

/* Sin fase 4 todavia, el generador de aislamiento incluira estas tablas */
IF OBJECT_ID(N'Aislamiento.fn_Filtro') IS NOT NULL
BEGIN
    IF OBJECT_ID(N'Aislamiento.Entidad_Organizacion') IS NULL
        THROW 58060, N'Falta la politica de aislamiento de Organizacion.', 1;
    IF NOT EXISTS (SELECT 1 FROM sys.security_predicates
                   WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Organizacion')
                     AND target_object_id = OBJECT_ID(N'Organizacion.Unidad'))
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.Unidad,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.Unidad,
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.Cargo,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.Cargo,
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.Ocupacion,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.Ocupacion,
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.Encargo,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.Encargo;');
END;

IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
BEGIN
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Organizacion.Unidad TO multientidad_aplicacion;
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Organizacion.Cargo TO multientidad_aplicacion;
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Organizacion.Ocupacion TO multientidad_aplicacion;
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Organizacion.Encargo TO multientidad_aplicacion;
END;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
