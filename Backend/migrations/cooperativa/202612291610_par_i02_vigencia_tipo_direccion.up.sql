-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 57971, N'Confirme CooperativaDB como destino.', 1;
IF NOT EXISTS (
    SELECT 1 FROM sys.extended_properties
    WHERE class=1 AND minor_id=0 AND major_id=OBJECT_ID(N'Catalogo.TipoDireccion',N'U')
      AND name=N'multientidad' AND CONVERT(nvarchar(30),value)=N'Común'
)
    THROW 57971, N'TipoDireccion debe ser un catálogo común de AIS-I02.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'Catalogo.TipoDireccion',N'VigenciaDesde') IS NULL
        ALTER TABLE Catalogo.TipoDireccion ADD VigenciaDesde date NULL;
    IF COL_LENGTH(N'Catalogo.TipoDireccion',N'VigenciaHasta') IS NULL
        ALTER TABLE Catalogo.TipoDireccion ADD VigenciaHasta date NULL;
    IF OBJECT_ID(N'Catalogo.CK_TipoDireccion_Vigencia',N'C') IS NULL
        EXEC(N'ALTER TABLE Catalogo.TipoDireccion WITH CHECK
            ADD CONSTRAINT CK_TipoDireccion_Vigencia CHECK (VigenciaHasta >= VigenciaDesde);');
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
