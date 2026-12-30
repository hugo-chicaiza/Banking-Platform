SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58096, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    DECLARE @columnas int = (SELECT COUNT(*) FROM sys.columns
        WHERE object_id IN (OBJECT_ID(N'Catalogo.MotivoBloqueoCuenta',N'U'), OBJECT_ID(N'Catalogo.InterbancariaMotivoRechazo',N'U'))
          AND name IN (N'VigenciaDesde',N'VigenciaHasta'));
    IF @columnas=0
    BEGIN
        COMMIT TRANSACTION;
        RETURN;
    END;
    IF @columnas<>4
        THROW 58096, N'Complete la migración antes de revertir el esquema parcial.', 1;
    DECLARE @configuradas bit;
    EXEC sys.sp_executesql N'SELECT @datos=IIF(EXISTS (
        SELECT 1 FROM Catalogo.MotivoBloqueoCuenta WITH (TABLOCKX,HOLDLOCK)
        WHERE VigenciaDesde IS NOT NULL OR VigenciaHasta IS NOT NULL
        UNION ALL
        SELECT 1 FROM Catalogo.InterbancariaMotivoRechazo WITH (TABLOCKX,HOLDLOCK)
        WHERE VigenciaDesde IS NOT NULL OR VigenciaHasta IS NOT NULL
    ),1,0);',N'@datos bit OUTPUT',@datos=@configuradas OUTPUT;
    IF @configuradas=1
        THROW 58096, N'La reversión eliminaría vigencias configuradas.', 1;
    IF OBJECT_ID(N'Catalogo.CK_MotivoBloqueoCuenta_Vigencia',N'C') IS NOT NULL
        ALTER TABLE Catalogo.MotivoBloqueoCuenta DROP CONSTRAINT CK_MotivoBloqueoCuenta_Vigencia;
    ALTER TABLE Catalogo.MotivoBloqueoCuenta DROP COLUMN VigenciaDesde,VigenciaHasta;
    IF OBJECT_ID(N'Catalogo.CK_InterbancariaMotivoRechazo_Vigencia',N'C') IS NOT NULL
        ALTER TABLE Catalogo.InterbancariaMotivoRechazo DROP CONSTRAINT CK_InterbancariaMotivoRechazo_Vigencia;
    ALTER TABLE Catalogo.InterbancariaMotivoRechazo DROP COLUMN VigenciaDesde,VigenciaHasta;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
