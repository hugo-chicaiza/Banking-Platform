-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57964, N'Confirme CooperativaDB como destino.', 1;
IF OBJECT_ID(N'Catalogo.Canton', N'U') IS NULL OR OBJECT_ID(N'Catalogo.Parroquia', N'U') IS NULL
    THROW 57964, N'Aplique primero la migración de geografía 202612281600.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Catalogo') AND is_enabled=1)
    THROW 57964, N'Se requiere la política activa de Catalogo.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID(N'Catalogo.ImportacionGeografia', N'U') IS NULL
    BEGIN
        CREATE TABLE Catalogo.ImportacionGeografia (
            IdEntidad smallint NOT NULL CONSTRAINT DF_ImportacionGeografia_IdEntidad
                DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
            IdImportacion int IDENTITY NOT NULL,
            CargadoPor int NOT NULL,
            Revision nvarchar(max) NOT NULL,
            CreadaUtc datetime2(3) NOT NULL
                CONSTRAINT DF_ImportacionGeografia_Fecha DEFAULT SYSUTCDATETIME(),
            AplicadaUtc datetime2(3) NULL,
            CONSTRAINT PK_ImportacionGeografia PRIMARY KEY (IdEntidad, IdImportacion),
            CONSTRAINT CK_ImportacionGeografia_Revision CHECK (ISJSON(Revision)=1)
        );
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
            @level0type=N'SCHEMA', @level0name=N'Catalogo',
            @level1type=N'TABLE', @level1name=N'ImportacionGeografia';
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Catalogo
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Catalogo.ImportacionGeografia,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Catalogo.ImportacionGeografia;');
    END;
    IF (SELECT COUNT(*) FROM sys.security_predicates
        WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Catalogo')
          AND target_object_id=OBJECT_ID(N'Catalogo.ImportacionGeografia')
          AND operation IS NULL AND predicate_type_desc IN ('FILTER','BLOCK')) <> 2
        THROW 57965, N'Falta el aislamiento de las cargas geográficas.', 1;
    IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    BEGIN
        GRANT SELECT, INSERT, UPDATE ON OBJECT::Catalogo.ImportacionGeografia TO multientidad_aplicacion;
        GRANT INSERT ON OBJECT::Catalogo.Canton TO multientidad_aplicacion;
        GRANT UPDATE ON OBJECT::Catalogo.Canton (VigenciaHasta) TO multientidad_aplicacion;
        GRANT INSERT ON OBJECT::Catalogo.Parroquia TO multientidad_aplicacion;
    END;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
