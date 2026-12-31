-- multientidad: una-vez
SET XACT_ABORT ON;
IF DB_NAME()=N'CooperativaDB' AND SESSION_CONTEXT(N'migration_database') IS NULL
    EXEC sys.sp_set_session_context N'migration_database', N'CooperativaDB';
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 57976, N'Confirme CooperativaDB como destino.', 1;

IF NOT EXISTS (
    SELECT 1 FROM sys.extended_properties
    WHERE class=1 AND minor_id=0 AND major_id=OBJECT_ID(N'Catalogo.TipoRetencion',N'U')
      AND name=N'multientidad' AND CONVERT(nvarchar(30),value)=N'Común'
)
    THROW 57976, N'TipoRetencion debe ser un catálogo común de AIS-I02.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'Catalogo.TipoRetencion', N'VigenciaDesde') IS NULL
        ALTER TABLE Catalogo.TipoRetencion ADD VigenciaDesde date NULL;
    IF COL_LENGTH(N'Catalogo.TipoRetencion', N'VigenciaHasta') IS NULL
        ALTER TABLE Catalogo.TipoRetencion ADD VigenciaHasta date NULL;
    IF OBJECT_ID(N'Catalogo.CK_TipoRetencion_Vigencia', N'C') IS NULL
        EXEC(N'ALTER TABLE Catalogo.TipoRetencion WITH CHECK ADD CONSTRAINT
            CK_TipoRetencion_Vigencia CHECK (VigenciaHasta>=VigenciaDesde);');
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
