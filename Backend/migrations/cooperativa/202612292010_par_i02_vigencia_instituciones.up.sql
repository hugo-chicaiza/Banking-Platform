-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58095, N'Confirme CooperativaDB como destino.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.extended_properties
    WHERE class=1 AND minor_id=0 AND name=N'multientidad'
      AND major_id=OBJECT_ID(N'Catalogo.InstitucionFinanciera',N'U')
      AND CONVERT(nvarchar(30),value)=N'Común')
    THROW 58095, N'InstitucionFinanciera debe ser un catálogo común de AIS-I02.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'Catalogo.InstitucionFinanciera', N'VigenciaDesde') IS NULL
        ALTER TABLE Catalogo.InstitucionFinanciera ADD VigenciaDesde date NULL;
    IF COL_LENGTH(N'Catalogo.InstitucionFinanciera', N'VigenciaHasta') IS NULL
        ALTER TABLE Catalogo.InstitucionFinanciera ADD VigenciaHasta date NULL;
    IF (SELECT COUNT(*) FROM sys.columns
        WHERE object_id=OBJECT_ID(N'Catalogo.InstitucionFinanciera')
          AND name IN (N'VigenciaDesde',N'VigenciaHasta')
          AND system_type_id=TYPE_ID(N'date') AND is_nullable=1) <> 2
        THROW 58095, N'Las columnas instaladas no coinciden con el contrato de vigencias.', 1;

    IF OBJECT_ID(N'Catalogo.CK_InstitucionFinanciera_Vigencia',N'C') IS NULL
        EXEC(N'ALTER TABLE Catalogo.InstitucionFinanciera WITH CHECK
            ADD CONSTRAINT CK_InstitucionFinanciera_Vigencia CHECK (VigenciaHasta >= VigenciaDesde);');
    ALTER TABLE Catalogo.InstitucionFinanciera WITH CHECK CHECK CONSTRAINT CK_InstitucionFinanciera_Vigencia;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
