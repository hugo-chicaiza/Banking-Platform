-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 57971, N'Confirme CooperativaDB como destino.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Catalogo') AND is_enabled=1)
    THROW 57971, N'Requiere la política activa de Catalogo.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID(N'Catalogo.DefinicionEntidad',N'U') IS NULL
       AND OBJECT_ID(N'Catalogo.ValorEntidad',N'U') IS NULL
    BEGIN
        CREATE TABLE Catalogo.DefinicionEntidad (
            IdEntidad smallint NOT NULL CONSTRAINT DF_DefinicionEntidad_IdEntidad
                DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
            IdCatalogo int IDENTITY NOT NULL,
            Codigo varchar(48) COLLATE Latin1_General_100_BIN2 NOT NULL,
            Nombre nvarchar(120) NOT NULL,
            CONSTRAINT PK_DefinicionEntidad PRIMARY KEY (IdEntidad,IdCatalogo),
            CONSTRAINT UQ_DefinicionEntidad_Codigo UNIQUE (IdEntidad,Codigo),
            CONSTRAINT CK_DefinicionEntidad_Contenido
                CHECK (LEN(Codigo)>0 AND Codigo NOT LIKE '%[^a-z0-9_-]%' AND LEN(TRIM(Nombre))>0)
        );
        CREATE TABLE Catalogo.ValorEntidad (
            IdEntidad smallint NOT NULL CONSTRAINT DF_ValorEntidad_IdEntidad
                DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
            IdCatalogo int NOT NULL,
            Codigo varchar(48) COLLATE Latin1_General_100_BIN2 NOT NULL,
            Nombre nvarchar(160) NOT NULL,
            VigenciaDesde date NOT NULL,
            VigenciaHasta date NULL,
            CONSTRAINT PK_ValorEntidad PRIMARY KEY (IdEntidad,IdCatalogo,Codigo,VigenciaDesde),
            CONSTRAINT FK_ValorEntidad_Definicion FOREIGN KEY (IdEntidad,IdCatalogo)
                REFERENCES Catalogo.DefinicionEntidad(IdEntidad,IdCatalogo),
            CONSTRAINT CK_ValorEntidad_Contenido
                CHECK (LEN(Codigo)>0 AND Codigo NOT LIKE '%[^a-zA-Z0-9_-]%' AND LEN(TRIM(Nombre))>0),
            CONSTRAINT CK_ValorEntidad_Vigencia CHECK (VigenciaHasta>=VigenciaDesde)
        );
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
            @level0type=N'SCHEMA', @level0name=N'Catalogo',
            @level1type=N'TABLE', @level1name=N'DefinicionEntidad';
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
            @level0type=N'SCHEMA', @level0name=N'Catalogo',
            @level1type=N'TABLE', @level1name=N'ValorEntidad';
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Catalogo
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Catalogo.DefinicionEntidad,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Catalogo.DefinicionEntidad,
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Catalogo.ValorEntidad,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Catalogo.ValorEntidad;');
    END;
    IF EXISTS (
        SELECT 1 FROM (VALUES (N'DefinicionEntidad'),(N'ValorEntidad')) AS t(Nombre)
        WHERE (SELECT COUNT(*) FROM sys.security_predicates d
               WHERE d.object_id=OBJECT_ID(N'Aislamiento.Entidad_Catalogo')
                 AND d.target_object_id=OBJECT_ID(N'Catalogo.'+t.Nombre) AND d.operation IS NULL
                 AND d.predicate_type_desc IN ('FILTER','BLOCK'))<>2
    )
        THROW 57972, N'Falta aislamiento para catálogos propios.', 1;
    IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    BEGIN
        GRANT SELECT,INSERT ON OBJECT::Catalogo.DefinicionEntidad TO multientidad_aplicacion;
        GRANT SELECT,INSERT ON OBJECT::Catalogo.ValorEntidad TO multientidad_aplicacion;
        GRANT UPDATE ON OBJECT::Catalogo.ValorEntidad (VigenciaHasta) TO multientidad_aplicacion;
    END;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
