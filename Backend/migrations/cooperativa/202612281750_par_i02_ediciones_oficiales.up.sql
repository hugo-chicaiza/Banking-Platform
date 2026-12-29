-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 57974, N'Confirme CooperativaDB como destino.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Catalogo') AND is_enabled=1)
    THROW 57974, N'Requiere aislamiento activo de Catalogo.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID(N'Catalogo.EdicionOficial',N'U') IS NULL
    BEGIN
        CREATE TABLE Catalogo.EdicionOficial (
            Catalogo varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
            VigenciaDesde date NOT NULL,
            VigenciaHasta date NULL,
            Version varchar(32) COLLATE Latin1_General_100_BIN2 NOT NULL,
            Fuente nvarchar(400) NOT NULL,
            Huella binary(32) NOT NULL,
            Total int NOT NULL,
            CONSTRAINT PK_EdicionOficial PRIMARY KEY (Catalogo,VigenciaDesde),
            CONSTRAINT UQ_EdicionOficial_Version UNIQUE (Catalogo,Version),
            CONSTRAINT CK_EdicionOficial_Vigencia CHECK (VigenciaHasta>=VigenciaDesde),
            CONSTRAINT CK_EdicionOficial_Total CHECK (Total BETWEEN 1 AND 5000)
        );
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común',
            @level0type=N'SCHEMA', @level0name=N'Catalogo',
            @level1type=N'TABLE', @level1name=N'EdicionOficial';
    END;
    IF OBJECT_ID(N'Catalogo.ValorOficial',N'U') IS NULL
    BEGIN
        CREATE TABLE Catalogo.ValorOficial (
            Catalogo varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
            VigenciaDesde date NOT NULL,
            Codigo varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
            Nombre nvarchar(2048) NOT NULL,
            Padre varchar(64) COLLATE Latin1_General_100_BIN2 NULL,
            CONSTRAINT PK_ValorOficial PRIMARY KEY (Catalogo,VigenciaDesde,Codigo),
            CONSTRAINT FK_ValorOficial_Edicion FOREIGN KEY (Catalogo,VigenciaDesde)
                REFERENCES Catalogo.EdicionOficial(Catalogo,VigenciaDesde),
            CONSTRAINT FK_ValorOficial_Padre FOREIGN KEY (Catalogo,VigenciaDesde,Padre)
                REFERENCES Catalogo.ValorOficial(Catalogo,VigenciaDesde,Codigo),
            CONSTRAINT CK_ValorOficial_Padre CHECK (Padre<>Codigo)
        );
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común',
            @level0type=N'SCHEMA', @level0name=N'Catalogo',
            @level1type=N'TABLE', @level1name=N'ValorOficial';
    END;
    IF OBJECT_ID(N'Catalogo.ImportacionOficial',N'U') IS NULL
    BEGIN
        CREATE TABLE Catalogo.ImportacionOficial (
            IdEntidad smallint NOT NULL CONSTRAINT DF_ImportacionOficial_IdEntidad
                DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
            IdImportacion int IDENTITY NOT NULL,
            CargadoPor int NOT NULL,
            Revision nvarchar(max) NOT NULL,
            CreadaUtc datetime2(3) NOT NULL CONSTRAINT DF_ImportacionOficial_Creada DEFAULT SYSUTCDATETIME(),
            AplicadaUtc datetime2(3) NULL,
            CONSTRAINT PK_ImportacionOficial PRIMARY KEY (IdEntidad,IdImportacion),
            CONSTRAINT CK_ImportacionOficial_Revision CHECK (ISJSON(Revision)=1)
        );
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
            @level0type=N'SCHEMA', @level0name=N'Catalogo',
            @level1type=N'TABLE', @level1name=N'ImportacionOficial';
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Catalogo
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Catalogo.ImportacionOficial,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Catalogo.ImportacionOficial;');
    END;
    IF (SELECT COUNT(*) FROM sys.security_predicates
        WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Catalogo')
          AND target_object_id=OBJECT_ID(N'Catalogo.ImportacionOficial')
          AND operation IS NULL AND predicate_type_desc IN ('FILTER','BLOCK'))<>2
        THROW 57975, N'La carga oficial requiere filtro y bloqueo por entidad.', 1;
    IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    BEGIN
        GRANT SELECT, INSERT ON OBJECT::Catalogo.EdicionOficial TO multientidad_aplicacion;
        GRANT UPDATE ON OBJECT::Catalogo.EdicionOficial (VigenciaHasta) TO multientidad_aplicacion;
        GRANT SELECT, INSERT ON OBJECT::Catalogo.ValorOficial TO multientidad_aplicacion;
        GRANT SELECT, INSERT ON OBJECT::Catalogo.ImportacionOficial TO multientidad_aplicacion;
        GRANT UPDATE ON OBJECT::Catalogo.ImportacionOficial (AplicadaUtc) TO multientidad_aplicacion;
    END;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
