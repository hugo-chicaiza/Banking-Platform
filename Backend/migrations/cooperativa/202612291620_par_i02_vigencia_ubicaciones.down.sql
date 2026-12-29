-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 57972, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'Catalogo.Paises',N'VigenciaDesde') IS NOT NULL
       AND COL_LENGTH(N'Catalogo.Paises',N'VigenciaHasta') IS NOT NULL
        EXEC(N'IF EXISTS (SELECT 1 FROM Catalogo.Paises WITH (TABLOCKX,HOLDLOCK)
                         WHERE VigenciaDesde IS NOT NULL OR VigenciaHasta IS NOT NULL)
            THROW 57972, N''Existen vigencias de países configuradas.'', 1;');
    IF COL_LENGTH(N'Catalogo.Ciudad',N'VigenciaDesde') IS NOT NULL
       AND COL_LENGTH(N'Catalogo.Ciudad',N'VigenciaHasta') IS NOT NULL
        EXEC(N'IF EXISTS (SELECT 1 FROM Catalogo.Ciudad WITH (TABLOCKX,HOLDLOCK)
                         WHERE VigenciaDesde IS NOT NULL OR VigenciaHasta IS NOT NULL)
            THROW 57972, N''Existen vigencias de ciudades configuradas.'', 1;');
    IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID(N'Catalogo.Paises')
               AND name IN (N'VigenciaDesde',N'VigenciaHasta') HAVING COUNT(*)=1)
        THROW 57972, N'El esquema de vigencias de países está incompleto.', 1;
    IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID(N'Catalogo.Ciudad')
               AND name IN (N'VigenciaDesde',N'VigenciaHasta') HAVING COUNT(*)=1)
        THROW 57972, N'El esquema de vigencias de ciudades está incompleto.', 1;

    IF OBJECT_ID(N'Catalogo.CK_Paises_Vigencia',N'C') IS NOT NULL
        ALTER TABLE Catalogo.Paises DROP CONSTRAINT CK_Paises_Vigencia;
    IF OBJECT_ID(N'Catalogo.CK_Ciudad_Vigencia',N'C') IS NOT NULL
        ALTER TABLE Catalogo.Ciudad DROP CONSTRAINT CK_Ciudad_Vigencia;
    IF COL_LENGTH(N'Catalogo.Paises',N'VigenciaDesde') IS NOT NULL
        ALTER TABLE Catalogo.Paises DROP COLUMN VigenciaDesde,VigenciaHasta;
    IF COL_LENGTH(N'Catalogo.Ciudad',N'VigenciaDesde') IS NOT NULL
        ALTER TABLE Catalogo.Ciudad DROP COLUMN VigenciaDesde,VigenciaHasta;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
