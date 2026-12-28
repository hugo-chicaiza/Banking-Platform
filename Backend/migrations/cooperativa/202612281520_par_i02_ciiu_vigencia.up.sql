-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57970, N'Confirme CooperativaDB como destino.', 1;
IF NOT EXISTS (
    SELECT 1 FROM sys.extended_properties
    WHERE class=1 AND minor_id=0 AND major_id=OBJECT_ID(N'Catalogo.ActividadEconomica')
      AND name=N'multientidad' AND CONVERT(nvarchar(30),value)=N'Común'
)
    THROW 57970, N'ActividadEconomica debe ser un catálogo común de AIS-I02.', 1;
IF OBJECT_ID(N'Aislamiento.fn_Filtro',N'IF') IS NULL
    OR OBJECT_ID(N'Aislamiento.fn_Bloqueo',N'IF') IS NULL
    THROW 57970, N'Faltan los predicados oficiales de AIS-I02.', 1;
IF EXISTS (
    SELECT 1 FROM sys.security_policies
    WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Catalogo') AND is_enabled=0
)
    THROW 57970, N'La política de Catalogo existe y está deshabilitada. Revise AIS-I02.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF COL_LENGTH(N'Catalogo.ActividadEconomica', N'VigenciaDesde') IS NULL
    ALTER TABLE Catalogo.ActividadEconomica ADD
        VigenciaDesde date NOT NULL
            CONSTRAINT DF_ActividadEconomica_VigenciaDesde DEFAULT (CONVERT(date,'00010101',112)),
        VigenciaHasta date NULL;
IF OBJECT_ID(N'Catalogo.CK_ActividadEconomica_Vigencia', N'C') IS NULL
    EXEC(N'ALTER TABLE Catalogo.ActividadEconomica WITH CHECK ADD
        CONSTRAINT CK_ActividadEconomica_Vigencia CHECK (VigenciaHasta >= VigenciaDesde);');
IF OBJECT_ID(N'Catalogo.ImportacionCiiu', N'U') IS NULL
BEGIN
    CREATE TABLE Catalogo.ImportacionCiiu (
        IdEntidad smallint NOT NULL CONSTRAINT DF_ImportacionCiiu_IdEntidad
            DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdImportacion int IDENTITY NOT NULL,
        CargadoPor int NOT NULL,
        Revision nvarchar(max) NOT NULL,
        CreadaUtc datetime2(3) NOT NULL CONSTRAINT DF_ImportacionCiiu_Fecha DEFAULT SYSUTCDATETIME(),
        AplicadaUtc datetime2(3) NULL,
        CONSTRAINT PK_ImportacionCiiu PRIMARY KEY (IdEntidad,IdImportacion),
        CONSTRAINT CK_ImportacionCiiu_Revision CHECK (ISJSON(Revision)=1)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad',@value=N'Propia',
        @level0type=N'SCHEMA',@level0name=N'Catalogo',@level1type=N'TABLE',@level1name=N'ImportacionCiiu';
    IF OBJECT_ID(N'Aislamiento.Entidad_Catalogo') IS NULL
        EXEC(N'CREATE SECURITY POLICY Aislamiento.Entidad_Catalogo
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Catalogo.ImportacionCiiu,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Catalogo.ImportacionCiiu
            WITH (STATE=ON);');
    ELSE
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Catalogo
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Catalogo.ImportacionCiiu,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Catalogo.ImportacionCiiu;');
END;
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    GRANT SELECT,INSERT,UPDATE ON OBJECT::Catalogo.ImportacionCiiu TO multientidad_aplicacion;
IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Catalogo')
      AND target_object_id=OBJECT_ID(N'Catalogo.ImportacionCiiu')
      AND operation IS NULL AND predicate_type_desc IN ('FILTER','BLOCK')) <> 2
    THROW 57970, N'El aislamiento de las cargas CIIU está incompleto.', 1;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
