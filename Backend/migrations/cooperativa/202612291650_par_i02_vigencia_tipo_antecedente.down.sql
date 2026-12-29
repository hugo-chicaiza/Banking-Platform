-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 57976, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'Catalogo.TipoAntecedente',N'VigenciaDesde') IS NOT NULL
        EXEC(N'IF EXISTS (SELECT 1 FROM Catalogo.TipoAntecedente WITH (UPDLOCK,HOLDLOCK)
                         WHERE VigenciaDesde IS NOT NULL)
            THROW 57976, N''Existen vigencias configuradas. No se pueden descartar.'', 1;');
    IF COL_LENGTH(N'Catalogo.TipoAntecedente',N'VigenciaHasta') IS NOT NULL
        EXEC(N'IF EXISTS (SELECT 1 FROM Catalogo.TipoAntecedente WITH (UPDLOCK,HOLDLOCK)
                         WHERE VigenciaHasta IS NOT NULL)
            THROW 57976, N''Existen vigencias configuradas. No se pueden descartar.'', 1;');
    IF OBJECT_ID(N'Catalogo.CK_TipoAntecedente_Vigencia',N'C') IS NOT NULL
        ALTER TABLE Catalogo.TipoAntecedente DROP CONSTRAINT CK_TipoAntecedente_Vigencia;
    IF COL_LENGTH(N'Catalogo.TipoAntecedente',N'VigenciaDesde') IS NOT NULL
        ALTER TABLE Catalogo.TipoAntecedente DROP COLUMN VigenciaDesde;
    IF COL_LENGTH(N'Catalogo.TipoAntecedente',N'VigenciaHasta') IS NOT NULL
        ALTER TABLE Catalogo.TipoAntecedente DROP COLUMN VigenciaHasta;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
