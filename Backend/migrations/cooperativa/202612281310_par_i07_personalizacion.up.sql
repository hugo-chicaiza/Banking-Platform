-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
IF NOT EXISTS (
    SELECT 1 FROM sys.security_policies
    WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Parametros') AND is_enabled=1
)
    THROW 57953, N'Se requiere aislamiento activo en Parametros.', 1;

BEGIN TRY
BEGIN TRANSACTION;

DECLARE @tablas TABLE (Nombre sysname NOT NULL PRIMARY KEY);
INSERT @tablas(Nombre) VALUES (N'CampoAdicional'), (N'CampoRol'), (N'CampoValor'),
    (N'Etiqueta'), (N'Ayuda'), (N'DisenoComprobante');

DECLARE @existentes int = (
    SELECT COUNT(*) FROM @tablas WHERE OBJECT_ID(N'Parametros.' + Nombre, N'U') IS NOT NULL
);
IF @existentes NOT IN (0, 6)
    THROW 57954, N'La instalacion de personalizacion esta incompleta.', 1;

IF @existentes = 0
BEGIN
    CREATE TABLE Parametros.CampoAdicional (
        IdEntidad smallint NOT NULL CONSTRAINT DF_CampoAdicional_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdCampo int IDENTITY(1,1) NOT NULL,
        Ambito varchar(10) NOT NULL,
        Clave varchar(48) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Etiqueta nvarchar(100) NOT NULL,
        Tipo varchar(10) NOT NULL,
        Obligatorio bit NOT NULL CONSTRAINT DF_CampoAdicional_Obligatorio DEFAULT (0),
        EsPersonal bit NOT NULL,
        Finalidad nvarchar(300) NULL,
        LongitudMaxima smallint NULL,
        Minimo decimal(18,4) NULL,
        Maximo decimal(18,4) NULL,
        Activo bit NOT NULL CONSTRAINT DF_CampoAdicional_Activo DEFAULT (1),
        CONSTRAINT PK_CampoAdicional PRIMARY KEY (IdEntidad, IdCampo),
        CONSTRAINT UQ_CampoAdicional_Clave UNIQUE (IdEntidad, Ambito, Clave),
        CONSTRAINT CK_CampoAdicional_Ambito
            CHECK (Ambito IN ('PRODUCTO', 'CLIENTE', 'GARANTIA', 'OFICINA', 'CANAL')),
        CONSTRAINT CK_CampoAdicional_Clave
            CHECK (LEN(Clave) > 0 AND Clave NOT LIKE '%[^a-z0-9_]%' AND LEN(TRIM(Etiqueta)) > 0),
        CONSTRAINT CK_CampoAdicional_Personal CHECK (
            (EsPersonal=0 AND Finalidad IS NULL)
            OR (EsPersonal=1 AND Finalidad IS NOT NULL AND LEN(TRIM(Finalidad)) > 0)
        ),
        CONSTRAINT CK_CampoAdicional_Tipo CHECK (
            Tipo IN ('TEXTO', 'ENTERO', 'DECIMAL', 'FECHA', 'BOOLEANO')
            AND (LongitudMaxima IS NULL OR (Tipo='TEXTO' AND LongitudMaxima BETWEEN 1 AND 1000))
            AND (Tipo IN ('ENTERO', 'DECIMAL') OR (Minimo IS NULL AND Maximo IS NULL))
            AND (Minimo IS NULL OR Maximo IS NULL OR Minimo <= Maximo)
            AND (Tipo<>'ENTERO' OR (
                (Minimo IS NULL OR Minimo=ROUND(Minimo, 0, 1))
                AND (Maximo IS NULL OR Maximo=ROUND(Maximo, 0, 1))
            ))
        )
    );
    CREATE TABLE Parametros.CampoRol (
        IdEntidad smallint NOT NULL CONSTRAINT DF_CampoRol_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdCampo int NOT NULL,
        Rol varchar(48) COLLATE Latin1_General_100_BIN2 NOT NULL,
        PuedeEditar bit NOT NULL CONSTRAINT DF_CampoRol_PuedeEditar DEFAULT (0),
        CONSTRAINT PK_CampoRol PRIMARY KEY (IdEntidad, IdCampo, Rol),
        CONSTRAINT FK_CampoRol_Campo FOREIGN KEY (IdEntidad, IdCampo)
            REFERENCES Parametros.CampoAdicional(IdEntidad, IdCampo),
        CONSTRAINT CK_CampoRol_Rol CHECK (LEN(Rol) > 0 AND Rol NOT LIKE '%[^A-Z_]%' )
    );
    CREATE TABLE Parametros.CampoValor (
        IdEntidad smallint NOT NULL CONSTRAINT DF_CampoValor_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdCampo int NOT NULL,
        ClaveRecurso varchar(96) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Valor nvarchar(1000) NOT NULL,
        CONSTRAINT PK_CampoValor PRIMARY KEY (IdEntidad, IdCampo, ClaveRecurso),
        CONSTRAINT FK_CampoValor_Campo FOREIGN KEY (IdEntidad, IdCampo)
            REFERENCES Parametros.CampoAdicional(IdEntidad, IdCampo),
        CONSTRAINT CK_CampoValor_Recurso CHECK (LEN(ClaveRecurso) > 0)
    );
    CREATE INDEX IX_CampoValor_Recurso ON Parametros.CampoValor(IdEntidad, ClaveRecurso, IdCampo);

    CREATE TABLE Parametros.Etiqueta (
        IdEntidad smallint NOT NULL CONSTRAINT DF_Etiqueta_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        Clave varchar(100) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Idioma varchar(16) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Texto nvarchar(200) NOT NULL,
        CONSTRAINT PK_Etiqueta PRIMARY KEY (IdEntidad, Clave, Idioma),
        CONSTRAINT CK_Etiqueta_Contenido
            CHECK (LEN(Clave) > 0 AND LEN(Idioma) > 0 AND LEN(TRIM(Texto)) > 0)
    );
    CREATE TABLE Parametros.Ayuda (
        IdEntidad smallint NOT NULL CONSTRAINT DF_Ayuda_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        Pantalla varchar(100) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Idioma varchar(16) COLLATE Latin1_General_100_BIN2 NOT NULL,
        VersionApp varchar(48) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Texto nvarchar(2000) NOT NULL,
        ManualClave varchar(100) COLLATE Latin1_General_100_BIN2 NULL,
        CONSTRAINT PK_Ayuda PRIMARY KEY (IdEntidad, Pantalla, Idioma, VersionApp),
        CONSTRAINT CK_Ayuda_Contenido CHECK (
            LEN(Pantalla) > 0 AND LEN(Idioma) > 0 AND LEN(VersionApp) > 0 AND LEN(TRIM(Texto)) > 0
            AND (ManualClave IS NULL OR (LEN(ManualClave) > 0 AND ManualClave NOT LIKE '%[^a-zA-Z0-9_-]%'))
        )
    );
    CREATE TABLE Parametros.DisenoComprobante (
        IdEntidad smallint NOT NULL CONSTRAINT DF_DisenoComprobante_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        Codigo varchar(48) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Titulo nvarchar(100) NOT NULL,
        Pie nvarchar(300) NULL,
        Formato varchar(10) NOT NULL,
        CONSTRAINT PK_DisenoComprobante PRIMARY KEY (IdEntidad, Codigo),
        CONSTRAINT CK_DisenoComprobante_Contenido
            CHECK (LEN(Codigo) > 0 AND LEN(TRIM(Titulo)) > 0 AND Formato IN ('ESTANDAR', 'COMPACTO'))
    );

    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Parametros', @level1type=N'TABLE', @level1name=N'CampoAdicional';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Parametros', @level1type=N'TABLE', @level1name=N'CampoRol';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Parametros', @level1type=N'TABLE', @level1name=N'CampoValor';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Parametros', @level1type=N'TABLE', @level1name=N'Etiqueta';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Parametros', @level1type=N'TABLE', @level1name=N'Ayuda';
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Parametros', @level1type=N'TABLE', @level1name=N'DisenoComprobante';

    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Parametros
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Parametros.CampoAdicional,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Parametros.CampoAdicional,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Parametros.CampoRol,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Parametros.CampoRol,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Parametros.CampoValor,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Parametros.CampoValor,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Parametros.Etiqueta,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Parametros.Etiqueta,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Parametros.Ayuda,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Parametros.Ayuda,
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Parametros.DisenoComprobante,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Parametros.DisenoComprobante;');
END;

IF EXISTS (
    SELECT 1 FROM @tablas AS t
    WHERE (SELECT COUNT(*) FROM sys.security_predicates AS p
           WHERE p.object_id=OBJECT_ID(N'Aislamiento.Entidad_Parametros')
             AND p.target_object_id=OBJECT_ID(N'Parametros.' + t.Nombre)
             AND p.operation IS NULL AND p.predicate_type_desc IN ('FILTER', 'BLOCK')) <> 2
)
    THROW 57954, N'Falta aislamiento en las tablas de personalizacion.', 1;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
