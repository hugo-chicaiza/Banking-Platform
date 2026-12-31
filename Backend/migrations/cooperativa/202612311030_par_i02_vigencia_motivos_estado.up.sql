-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58262, N'Confirme CooperativaDB como destino.', 1;
IF (SELECT COUNT(*) FROM sys.extended_properties
    WHERE class=1 AND minor_id=0 AND name=N'multientidad'
      AND major_id IN (OBJECT_ID(N'Catalogo.MotivoEstadoCuenta',N'U'), OBJECT_ID(N'Catalogo.MotivoEstadoTarjeta',N'U'))
      AND CONVERT(nvarchar(30),value)=N'Común') <> 2
    THROW 58262, N'Los motivos de estado deben ser catálogos comunes de AIS-I02.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'Catalogo.MotivoEstadoCuenta', N'VigenciaDesde') IS NULL
        ALTER TABLE Catalogo.MotivoEstadoCuenta ADD VigenciaDesde date NULL;
    IF COL_LENGTH(N'Catalogo.MotivoEstadoCuenta', N'VigenciaHasta') IS NULL
        ALTER TABLE Catalogo.MotivoEstadoCuenta ADD VigenciaHasta date NULL;
    IF OBJECT_ID(N'Catalogo.CK_MotivoEstadoCuenta_Vigencia', N'C') IS NULL
        EXEC(N'ALTER TABLE Catalogo.MotivoEstadoCuenta WITH CHECK
            ADD CONSTRAINT CK_MotivoEstadoCuenta_Vigencia CHECK (VigenciaHasta >= VigenciaDesde);');
    ALTER TABLE Catalogo.MotivoEstadoCuenta WITH CHECK CHECK CONSTRAINT CK_MotivoEstadoCuenta_Vigencia;

    IF COL_LENGTH(N'Catalogo.MotivoEstadoTarjeta', N'VigenciaDesde') IS NULL
        ALTER TABLE Catalogo.MotivoEstadoTarjeta ADD VigenciaDesde date NULL;
    IF COL_LENGTH(N'Catalogo.MotivoEstadoTarjeta', N'VigenciaHasta') IS NULL
        ALTER TABLE Catalogo.MotivoEstadoTarjeta ADD VigenciaHasta date NULL;
    IF OBJECT_ID(N'Catalogo.CK_MotivoEstadoTarjeta_Vigencia', N'C') IS NULL
        EXEC(N'ALTER TABLE Catalogo.MotivoEstadoTarjeta WITH CHECK
            ADD CONSTRAINT CK_MotivoEstadoTarjeta_Vigencia CHECK (VigenciaHasta >= VigenciaDesde);');
    ALTER TABLE Catalogo.MotivoEstadoTarjeta WITH CHECK CHECK CONSTRAINT CK_MotivoEstadoTarjeta_Vigencia;
    IF (SELECT COUNT(*) FROM sys.columns
        WHERE object_id IN (OBJECT_ID(N'Catalogo.MotivoEstadoCuenta',N'U'), OBJECT_ID(N'Catalogo.MotivoEstadoTarjeta',N'U'))
          AND name IN (N'VigenciaDesde', N'VigenciaHasta')
          AND system_type_id=TYPE_ID(N'date') AND is_nullable=1) <> 4
        THROW 58262, N'Las columnas instaladas no coinciden con el contrato de vigencias.', 1;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
