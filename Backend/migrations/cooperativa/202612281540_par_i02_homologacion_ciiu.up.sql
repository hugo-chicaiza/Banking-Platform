-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base de destino de homologaciones CIIU.', 1;
IF COL_LENGTH(N'Catalogo.ActividadEconomica', N'VigenciaDesde') IS NULL
    OR COL_LENGTH(N'Catalogo.ActividadEconomica', N'VigenciaHasta') IS NULL
    THROW 57953, N'Aplique primero la migración de vigencia CIIU 202612281520.', 1;
IF OBJECT_ID(N'Aislamiento.fn_Filtro', N'IF') IS NULL
    OR OBJECT_ID(N'Aislamiento.fn_Bloqueo', N'IF') IS NULL
    THROW 57953, N'Faltan los predicados oficiales de aislamiento.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Catalogo.HomologacionCiiu', N'U') IS NULL
BEGIN
    CREATE TABLE Catalogo.HomologacionCiiu (
        IdEntidad smallint NOT NULL CONSTRAINT DF_HomologacionCiiu_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdHomologacion bigint IDENTITY NOT NULL,
        IdActividadEconomica int NOT NULL REFERENCES Catalogo.ActividadEconomica(IdActividadEconomica),
        Sistema varchar(12) NOT NULL,
        CodigoExterno varchar(40) NOT NULL,
        VigenciaDesde date NOT NULL,
        VigenciaHasta date NULL,
        CONSTRAINT PK_HomologacionCiiu PRIMARY KEY (IdEntidad, IdHomologacion),
        CONSTRAINT UQ_HomologacionCiiu_Vigencia UNIQUE (IdEntidad, IdActividadEconomica, Sistema, VigenciaDesde),
        CONSTRAINT CK_HomologacionCiiu_Sistema CHECK (Sistema IN ('SEPS','BURO','RED','ASEGURADORA')),
        CONSTRAINT CK_HomologacionCiiu_Codigo CHECK (LEN(CodigoExterno)>0),
        CONSTRAINT CK_HomologacionCiiu_Vigencia CHECK (VigenciaHasta IS NULL OR VigenciaDesde<=VigenciaHasta)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Catalogo', @level1type=N'TABLE', @level1name=N'HomologacionCiiu';
    EXEC(N'CREATE SECURITY POLICY Aislamiento.Entidad_HomologacionCiiu
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Catalogo.HomologacionCiiu,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Catalogo.HomologacionCiiu
        WITH (STATE=ON);');
END;
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    GRANT SELECT, INSERT ON OBJECT::Catalogo.HomologacionCiiu TO multientidad_aplicacion;
IF (SELECT COUNT(*) FROM sys.security_predicates d
    JOIN sys.security_policies p ON p.object_id=d.object_id
    WHERE p.is_enabled=1 AND d.target_object_id=OBJECT_ID(N'Catalogo.HomologacionCiiu')
      AND p.object_id=OBJECT_ID(N'Aislamiento.Entidad_HomologacionCiiu')
      AND d.operation IS NULL AND d.predicate_type_desc IN ('FILTER','BLOCK'))<>2
    THROW 57954,N'El aislamiento de homologaciones CIIU no está activo.',1;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
