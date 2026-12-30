-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58096, N'Confirme CooperativaDB como destino.', 1;
IF (SELECT COUNT(*) FROM sys.extended_properties
    WHERE class=1 AND minor_id=0 AND name=N'multientidad'
      AND major_id IN (OBJECT_ID(N'Catalogo.MotivoBloqueoCuenta',N'U'), OBJECT_ID(N'Catalogo.InterbancariaMotivoRechazo',N'U'))
      AND CONVERT(nvarchar(30),value)=N'Común') <> 2
    THROW 58096, N'Los motivos existentes deben ser catálogos comunes de AIS-I02.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'Catalogo.MotivoBloqueoCuenta',N'VigenciaDesde') IS NULL
        ALTER TABLE Catalogo.MotivoBloqueoCuenta ADD VigenciaDesde date NULL;
    IF COL_LENGTH(N'Catalogo.MotivoBloqueoCuenta',N'VigenciaHasta') IS NULL
        ALTER TABLE Catalogo.MotivoBloqueoCuenta ADD VigenciaHasta date NULL;
    IF COL_LENGTH(N'Catalogo.InterbancariaMotivoRechazo',N'VigenciaDesde') IS NULL
        ALTER TABLE Catalogo.InterbancariaMotivoRechazo ADD VigenciaDesde date NULL;
    IF COL_LENGTH(N'Catalogo.InterbancariaMotivoRechazo',N'VigenciaHasta') IS NULL
        ALTER TABLE Catalogo.InterbancariaMotivoRechazo ADD VigenciaHasta date NULL;
    IF (SELECT COUNT(*) FROM sys.columns
        WHERE object_id IN (OBJECT_ID(N'Catalogo.MotivoBloqueoCuenta',N'U'), OBJECT_ID(N'Catalogo.InterbancariaMotivoRechazo',N'U'))
          AND name IN (N'VigenciaDesde',N'VigenciaHasta')
          AND system_type_id=TYPE_ID(N'date') AND is_nullable=1) <> 4
        THROW 58096, N'Las columnas instaladas no coinciden con el contrato de vigencias.', 1;

    IF OBJECT_ID(N'Catalogo.CK_MotivoBloqueoCuenta_Vigencia',N'C') IS NULL
        EXEC(N'ALTER TABLE Catalogo.MotivoBloqueoCuenta WITH CHECK
            ADD CONSTRAINT CK_MotivoBloqueoCuenta_Vigencia CHECK (VigenciaHasta >= VigenciaDesde);');
    ALTER TABLE Catalogo.MotivoBloqueoCuenta WITH CHECK CHECK CONSTRAINT CK_MotivoBloqueoCuenta_Vigencia;
    IF OBJECT_ID(N'Catalogo.CK_InterbancariaMotivoRechazo_Vigencia',N'C') IS NULL
        EXEC(N'ALTER TABLE Catalogo.InterbancariaMotivoRechazo WITH CHECK
            ADD CONSTRAINT CK_InterbancariaMotivoRechazo_Vigencia CHECK (VigenciaHasta >= VigenciaDesde);');
    ALTER TABLE Catalogo.InterbancariaMotivoRechazo WITH CHECK CHECK CONSTRAINT CK_InterbancariaMotivoRechazo_Vigencia;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
