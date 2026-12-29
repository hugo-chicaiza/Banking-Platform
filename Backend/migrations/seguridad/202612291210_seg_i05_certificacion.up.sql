-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58073, N'Confirme SeguridadDB como destino de SEG-I05.', 1;
IF OBJECT_ID(N'Organizacion.Ocupacion', N'U') IS NULL
   OR NOT EXISTS (
       SELECT 1 FROM sys.security_policies
       WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Seguridad') AND is_enabled = 1
   )
    THROW 58074, N'SEG-I05 requiere el organigrama y el aislamiento de SeguridadDB.', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF OBJECT_ID(N'Seguridad.CampanaCertificacion', N'U') IS NULL
BEGIN
    CREATE TABLE Seguridad.CampanaCertificacion (
        IdEntidad smallint NOT NULL CONSTRAINT DF_CampanaCertificacion_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdCampana int IDENTITY NOT NULL,
        PeriodoDesde date NOT NULL,
        PeriodoHasta date NOT NULL,
        VenceUTC datetime2(3) NOT NULL,
        CreadaUTC datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
        CerradaUTC datetime2(3) NULL,
        CONSTRAINT PK_CampanaCertificacion PRIMARY KEY (IdEntidad, IdCampana),
        CONSTRAINT FK_CampanaCertificacion_Entidad FOREIGN KEY (IdEntidad)
            REFERENCES Organizacion.Entidad(IdEntidad),
        CONSTRAINT CK_CampanaCertificacion_Periodo CHECK (PeriodoHasta >= PeriodoDesde),
        CONSTRAINT CK_CampanaCertificacion_Fechas CHECK (
            VenceUTC >= CreadaUTC AND (CerradaUTC IS NULL OR CerradaUTC >= CreadaUTC)
        )
    );
    CREATE UNIQUE INDEX UX_CampanaCertificacion_Abierta
        ON Seguridad.CampanaCertificacion (IdEntidad, PeriodoDesde, PeriodoHasta)
        WHERE CerradaUTC IS NULL;

    CREATE TABLE Seguridad.AccesoPorCertificar (
        IdEntidad smallint NOT NULL CONSTRAINT DF_AccesoPorCertificar_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdCampana int NOT NULL,
        IdAcceso int IDENTITY NOT NULL,
        TipoCuenta varchar(12) NOT NULL,
        ReferenciaCuenta varchar(100) NOT NULL,
        UsuarioID int NULL,
        CodigoAcceso varchar(100) NOT NULL,
        ResponsableID int NOT NULL,
        Decision varchar(10) NULL,
        Comentario nvarchar(500) NULL,
        DecididoPor int NULL,
        FechaDecisionUTC datetime2(3) NULL,
        CONSTRAINT PK_AccesoPorCertificar PRIMARY KEY (IdEntidad, IdCampana, IdAcceso),
        CONSTRAINT UQ_AccesoPorCertificar_Acceso UNIQUE (
            IdEntidad, IdCampana, TipoCuenta, ReferenciaCuenta, CodigoAcceso
        ),
        CONSTRAINT FK_AccesoPorCertificar_Campana FOREIGN KEY (IdEntidad, IdCampana)
            REFERENCES Seguridad.CampanaCertificacion(IdEntidad, IdCampana),
        CONSTRAINT FK_AccesoPorCertificar_Usuario FOREIGN KEY (IdEntidad, UsuarioID)
            REFERENCES Organizacion.Usuarios(IdEntidad, UsuarioID),
        CONSTRAINT FK_AccesoPorCertificar_Responsable FOREIGN KEY (IdEntidad, ResponsableID)
            REFERENCES Organizacion.Usuarios(IdEntidad, UsuarioID),
        CONSTRAINT FK_AccesoPorCertificar_Decisor FOREIGN KEY (IdEntidad, DecididoPor)
            REFERENCES Organizacion.Usuarios(IdEntidad, UsuarioID),
        CONSTRAINT CK_AccesoPorCertificar_Tipo CHECK (
            (TipoCuenta IN ('Personal', 'Tercero') AND UsuarioID IS NOT NULL)
            OR (TipoCuenta IN ('Aplicacion', 'Sistema') AND UsuarioID IS NULL)
        ),
        CONSTRAINT CK_AccesoPorCertificar_Claves CHECK (
            LEN(TRIM(ReferenciaCuenta)) > 0 AND LEN(TRIM(CodigoAcceso)) > 0
        ),
        CONSTRAINT CK_AccesoPorCertificar_OtraPersona CHECK (
            UsuarioID IS NULL OR (ResponsableID <> UsuarioID AND
                (DecididoPor IS NULL OR DecididoPor <> UsuarioID))
        ),
        CONSTRAINT CK_AccesoPorCertificar_Decision CHECK (
            (Decision IS NULL AND Comentario IS NULL AND DecididoPor IS NULL AND FechaDecisionUTC IS NULL)
            OR (Decision IS NOT NULL AND Decision IN ('Confirmar', 'Retirar') AND Comentario IS NOT NULL
                AND LEN(TRIM(Comentario)) > 0 AND DecididoPor IS NOT NULL AND FechaDecisionUTC IS NOT NULL)
        ),
        INDEX IX_AccesoPorCertificar_Responsable (IdEntidad, ResponsableID, IdCampana, Decision)
    );

    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Seguridad', @level1type=N'TABLE', @level1name=N'CampanaCertificacion';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Seguridad', @level1type=N'TABLE', @level1name=N'AccesoPorCertificar';

    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.CampanaCertificacion,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.CampanaCertificacion,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.AccesoPorCertificar,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.AccesoPorCertificar;');
END;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
