-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57972, N'Confirme CooperativaDB como destino.', 1;

IF (SELECT COUNT(*) FROM sys.extended_properties
    WHERE class=1 AND minor_id=0 AND name=N'multientidad'
      AND major_id IN (OBJECT_ID(N'Catalogo.Paises',N'U'),OBJECT_ID(N'Catalogo.Ciudad',N'U'))
      AND CONVERT(nvarchar(30),value)=N'Común') <> 2
    THROW 57972, N'Países y ciudades deben estar registrados como catálogos comunes de AIS-I02.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'Catalogo.Paises',N'VigenciaDesde') IS NULL
        ALTER TABLE Catalogo.Paises ADD VigenciaDesde date NULL;
    IF COL_LENGTH(N'Catalogo.Paises',N'VigenciaHasta') IS NULL
        ALTER TABLE Catalogo.Paises ADD VigenciaHasta date NULL;
    IF COL_LENGTH(N'Catalogo.Ciudad',N'VigenciaDesde') IS NULL
        ALTER TABLE Catalogo.Ciudad ADD VigenciaDesde date NULL;
    IF COL_LENGTH(N'Catalogo.Ciudad',N'VigenciaHasta') IS NULL
        ALTER TABLE Catalogo.Ciudad ADD VigenciaHasta date NULL;

    IF (SELECT COUNT(*) FROM sys.columns
        WHERE object_id IN (OBJECT_ID(N'Catalogo.Paises'),OBJECT_ID(N'Catalogo.Ciudad'))
          AND name IN (N'VigenciaDesde',N'VigenciaHasta')
          AND system_type_id=TYPE_ID(N'date') AND is_nullable=1) <> 4
        THROW 57972, N'Las columnas de vigencia preexistentes tienen un tipo incompatible.', 1;

    IF OBJECT_ID(N'Catalogo.CK_Paises_Vigencia',N'C') IS NULL
        EXEC(N'ALTER TABLE Catalogo.Paises WITH CHECK ADD CONSTRAINT CK_Paises_Vigencia
            CHECK (VigenciaHasta >= VigenciaDesde);');
    IF OBJECT_ID(N'Catalogo.CK_Ciudad_Vigencia',N'C') IS NULL
        EXEC(N'ALTER TABLE Catalogo.Ciudad WITH CHECK ADD CONSTRAINT CK_Ciudad_Vigencia
            CHECK (VigenciaHasta >= VigenciaDesde);');
    ALTER TABLE Catalogo.Paises WITH CHECK CHECK CONSTRAINT CK_Paises_Vigencia;
    ALTER TABLE Catalogo.Ciudad WITH CHECK CHECK CONSTRAINT CK_Ciudad_Vigencia;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
