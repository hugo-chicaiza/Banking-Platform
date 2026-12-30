-- multientidad: una-vez
SET XACT_ABORT ON;
IF DB_NAME()=N'CooperativaDB' AND SESSION_CONTEXT(N'migration_database') IS NULL
    EXEC sys.sp_set_session_context N'migration_database', N'CooperativaDB';
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 57975, N'Confirme CooperativaDB como destino.', 1;
IF NOT EXISTS (
    SELECT 1 FROM sys.extended_properties
    WHERE class=1 AND minor_id=0 AND major_id=OBJECT_ID(N'Catalogo.ClaseDocumentoCliente',N'U')
      AND name=N'multientidad' AND CONVERT(nvarchar(30),value)=N'Común'
)
    THROW 57975, N'ClaseDocumentoCliente debe ser un catálogo común de AIS-I02.', 1;
BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'Catalogo.ClaseDocumentoCliente', N'VigenciaDesde') IS NULL
        ALTER TABLE Catalogo.ClaseDocumentoCliente ADD VigenciaDesde date NULL;
    IF COL_LENGTH(N'Catalogo.ClaseDocumentoCliente', N'VigenciaHasta') IS NULL
        ALTER TABLE Catalogo.ClaseDocumentoCliente ADD VigenciaHasta date NULL;
    IF OBJECT_ID(N'Catalogo.CK_ClaseDocumentoCliente_Vigencia', N'C') IS NULL
        EXEC(N'ALTER TABLE Catalogo.ClaseDocumentoCliente WITH CHECK ADD CONSTRAINT
            CK_ClaseDocumentoCliente_Vigencia CHECK (VigenciaHasta>=VigenciaDesde);');
    IF OBJECT_ID(N'Catalogo.CK_ClaseDocumentoCliente_EvidenciaVigencia', N'C') IS NULL
        EXEC(N'ALTER TABLE Catalogo.ClaseDocumentoCliente WITH CHECK ADD CONSTRAINT
            CK_ClaseDocumentoCliente_EvidenciaVigencia CHECK (
                (VigenciaDesde IS NULL AND VigenciaHasta IS NULL)
                OR (ObligatorioNatural=0 AND ObligatorioJuridico=0 AND Codigo NOT IN (
                    ''PASAPORTE_DATOS'', ''RESPALDO_TUTOR'', ''LEVANTAMIENTO_JUDICIAL'', ''ORDEN_PAGO_JUDICIAL''
                ))
            );');
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
