-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58070, N'Confirme SeguridadDB como destino de SEG-I03.', 1;
IF COL_LENGTH(N'Seguridad.AccesoFuncionRol', N'IdEntidad') IS NULL
   OR COL_LENGTH(N'Seguridad.PestanaRol', N'IdEntidad') IS NULL
   OR NOT EXISTS (
       SELECT 1 FROM sys.security_policies
       WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Seguridad') AND is_enabled = 1
   )
    THROW 58071, N'Complete el aislamiento multientidad de SeguridadDB antes de SEG-I03.', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF OBJECT_ID(N'Seguridad.PermisoIncompatible', N'U') IS NULL
BEGIN
    CREATE TABLE Seguridad.PermisoIncompatible (
        IdEntidad smallint NOT NULL CONSTRAINT DF_PermisoIncompatible_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        PermisoA varchar(100) COLLATE Latin1_General_100_BIN2 NOT NULL,
        PermisoB varchar(100) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Motivo nvarchar(300) NOT NULL,
        CONSTRAINT PK_PermisoIncompatible PRIMARY KEY (IdEntidad, PermisoA, PermisoB),
        CONSTRAINT FK_PermisoIncompatible_Entidad FOREIGN KEY (IdEntidad)
            REFERENCES Organizacion.Entidad(IdEntidad),
        CONSTRAINT CK_PermisoIncompatible_Par CHECK (LEN(TRIM(PermisoA)) > 0 AND PermisoA < PermisoB),
        CONSTRAINT CK_PermisoIncompatible_Motivo CHECK (LEN(TRIM(Motivo)) > 0)
    );
    CREATE TABLE Seguridad.HorarioRolPermiso (
        IdEntidad smallint NOT NULL CONSTRAINT DF_HorarioRolPermiso_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        Rol varchar(64) NOT NULL,
        Permiso varchar(100) NOT NULL,
        DiaSemana tinyint NOT NULL, -- ISO: lunes = 1
        HoraDesde time(0) NOT NULL,
        HoraHasta time(0) NOT NULL,
        CONSTRAINT PK_HorarioRolPermiso PRIMARY KEY (IdEntidad, Rol, Permiso, DiaSemana, HoraDesde),
        CONSTRAINT FK_HorarioRolPermiso_Entidad FOREIGN KEY (IdEntidad)
            REFERENCES Organizacion.Entidad(IdEntidad),
        CONSTRAINT CK_HorarioRolPermiso_Intervalo CHECK (
            DiaSemana BETWEEN 1 AND 7 AND HoraDesde < HoraHasta
        ),
        CONSTRAINT CK_HorarioRolPermiso_Claves CHECK (LEN(TRIM(Rol)) > 0 AND LEN(TRIM(Permiso)) > 0)
    );
    CREATE TABLE Seguridad.PermisoCampoRol (
        IdEntidad smallint NOT NULL CONSTRAINT DF_PermisoCampoRol_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        Rol varchar(64) NOT NULL,
        Recurso varchar(100) NOT NULL,
        Campo varchar(100) NOT NULL,
        PuedeVer bit NOT NULL,
        PuedeEditar bit NOT NULL,
        CONSTRAINT PK_PermisoCampoRol PRIMARY KEY (IdEntidad, Rol, Recurso, Campo),
        CONSTRAINT FK_PermisoCampoRol_Entidad FOREIGN KEY (IdEntidad)
            REFERENCES Organizacion.Entidad(IdEntidad),
        CONSTRAINT CK_PermisoCampoRol_Edicion CHECK (PuedeEditar = 0 OR PuedeVer = 1),
        CONSTRAINT CK_PermisoCampoRol_Claves CHECK (
            LEN(TRIM(Rol)) > 0 AND LEN(TRIM(Recurso)) > 0 AND LEN(TRIM(Campo)) > 0
        )
    );
    CREATE TABLE Seguridad.RolCritico (
        IdEntidad smallint NOT NULL CONSTRAINT DF_RolCritico_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        Rol varchar(64) NOT NULL,
        Motivo nvarchar(300) NOT NULL,
        CONSTRAINT PK_RolCritico PRIMARY KEY (IdEntidad, Rol),
        CONSTRAINT FK_RolCritico_Entidad FOREIGN KEY (IdEntidad)
            REFERENCES Organizacion.Entidad(IdEntidad),
        CONSTRAINT CK_RolCritico_Claves CHECK (LEN(TRIM(Rol)) > 0 AND LEN(TRIM(Motivo)) > 0)
    );
    INSERT Seguridad.PermisoIncompatible (IdEntidad, PermisoA, PermisoB, Motivo)
    SELECT IdEntidad, 'tarjetas.aprobarSolicitud', 'tarjetas.emitir',
           N'La emisión y la aprobación de la tarjeta se separan.'
    FROM Organizacion.Entidad WHERE Estado = 'A';

    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Seguridad', @level1type=N'TABLE', @level1name=N'PermisoIncompatible';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Seguridad', @level1type=N'TABLE', @level1name=N'HorarioRolPermiso';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Seguridad', @level1type=N'TABLE', @level1name=N'PermisoCampoRol';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Seguridad', @level1type=N'TABLE', @level1name=N'RolCritico';

    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.PermisoIncompatible,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.PermisoIncompatible,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.HorarioRolPermiso,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.HorarioRolPermiso,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.PermisoCampoRol,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.PermisoCampoRol,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.RolCritico,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.RolCritico;');
END;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
