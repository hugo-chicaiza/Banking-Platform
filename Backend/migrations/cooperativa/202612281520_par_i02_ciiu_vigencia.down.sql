-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57970, N'Confirme CooperativaDB como destino.', 1;
BEGIN TRY
BEGIN TRANSACTION;
-- Se bloquea el rollback si perdería vigencias o el historial de las cargas.
IF OBJECT_ID(N'Catalogo.ImportacionCiiu', N'U') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM sys.security_predicates
        WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Catalogo')
          AND target_object_id<>OBJECT_ID(N'Catalogo.ImportacionCiiu'))
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Catalogo
            DROP FILTER PREDICATE ON Catalogo.ImportacionCiiu,
            DROP BLOCK PREDICATE ON Catalogo.ImportacionCiiu;');
    ELSE
        EXEC(N'DROP SECURITY POLICY IF EXISTS Aislamiento.Entidad_Catalogo;');
    EXEC(N'IF EXISTS (SELECT 1 FROM Catalogo.ImportacionCiiu WITH (TABLOCKX,HOLDLOCK))
        THROW 57970, N''Exporte y concilie las cargas antes de revertir.'', 1;');
    DROP TABLE Catalogo.ImportacionCiiu;
END;
IF COL_LENGTH(N'Catalogo.ActividadEconomica',N'VigenciaDesde') IS NOT NULL
BEGIN
    EXEC(N'IF EXISTS (SELECT 1 FROM Catalogo.ActividadEconomica
        WHERE VigenciaDesde<>CONVERT(date,''00010101'',112) OR VigenciaHasta IS NOT NULL)
        THROW 57970,N''Existen valores con vigencias que deben conservarse.'',1;');
    ALTER TABLE Catalogo.ActividadEconomica DROP CONSTRAINT
        CK_ActividadEconomica_Vigencia,DF_ActividadEconomica_VigenciaDesde;
    ALTER TABLE Catalogo.ActividadEconomica DROP COLUMN VigenciaDesde,VigenciaHasta;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
