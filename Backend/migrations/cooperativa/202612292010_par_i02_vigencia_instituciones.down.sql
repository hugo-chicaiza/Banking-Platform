SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58095, N'Confirme CooperativaDB como destino.', 1;
IF COL_LENGTH(N'Catalogo.InstitucionFinanciera', N'VigenciaDesde') IS NULL
   AND COL_LENGTH(N'Catalogo.InstitucionFinanciera', N'VigenciaHasta') IS NULL
    RETURN;

BEGIN TRY
    BEGIN TRANSACTION;
    DECLARE @bloqueada bit = 0;
    IF COL_LENGTH(N'Catalogo.InstitucionFinanciera', N'VigenciaDesde') IS NOT NULL
        EXEC sys.sp_executesql
            N'SELECT @datos=IIF(EXISTS(SELECT 1 FROM Catalogo.InstitucionFinanciera WITH (TABLOCKX,HOLDLOCK) WHERE VigenciaDesde IS NOT NULL),1,@datos)',
            N'@datos bit OUTPUT', @datos=@bloqueada OUTPUT;
    IF COL_LENGTH(N'Catalogo.InstitucionFinanciera', N'VigenciaHasta') IS NOT NULL
        EXEC sys.sp_executesql
            N'SELECT @datos=IIF(EXISTS(SELECT 1 FROM Catalogo.InstitucionFinanciera WITH (TABLOCKX,HOLDLOCK) WHERE VigenciaHasta IS NOT NULL),1,@datos)',
            N'@datos bit OUTPUT', @datos=@bloqueada OUTPUT;
    IF @bloqueada=1
        THROW 58095, N'La reversión eliminaría vigencias configuradas.', 1;

    IF OBJECT_ID(N'Catalogo.CK_InstitucionFinanciera_Vigencia',N'C') IS NOT NULL
        ALTER TABLE Catalogo.InstitucionFinanciera DROP CONSTRAINT CK_InstitucionFinanciera_Vigencia;
    IF COL_LENGTH(N'Catalogo.InstitucionFinanciera', N'VigenciaDesde') IS NOT NULL
        ALTER TABLE Catalogo.InstitucionFinanciera DROP COLUMN VigenciaDesde;
    IF COL_LENGTH(N'Catalogo.InstitucionFinanciera', N'VigenciaHasta') IS NOT NULL
        ALTER TABLE Catalogo.InstitucionFinanciera DROP COLUMN VigenciaHasta;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
