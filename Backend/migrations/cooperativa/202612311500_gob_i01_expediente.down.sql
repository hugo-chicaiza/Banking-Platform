-- multientidad: una-vez
/* Revierte el expediente. Se niega si hay datos registrados. Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58295, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Organizacion.DocumentoGobierno', N'U') IS NOT NULL
BEGIN
    -- Con la politica activa ni dbo ve las filas sin contexto: se apaga para mirar.
    -- Todo impedimento cuelga de una declaracion.
    ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion WITH (STATE = OFF);
    IF EXISTS (SELECT 1 FROM Organizacion.DocumentoGobierno WITH (UPDLOCK, HOLDLOCK))
       OR EXISTS (SELECT 1 FROM Organizacion.DeclaracionGobierno WITH (UPDLOCK, HOLDLOCK))
       OR EXISTS (SELECT 1 FROM Organizacion.ParentescoGobierno WITH (UPDLOCK, HOLDLOCK))
        THROW 58299, N'La reversion eliminaria expedientes registrados.', 1;
    DECLARE @antiguedad int;
    EXEC sys.sp_executesql
        N'SELECT @n = COUNT(*) FROM Organizacion.OrganoGobierno WITH (UPDLOCK, HOLDLOCK)
          WHERE AntiguedadMinimaAnios IS NOT NULL', N'@n int OUTPUT', @antiguedad OUTPUT;
    IF @antiguedad > 0
        THROW 58300, N'La reversion eliminaria la antiguedad del estatuto.', 1;
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        DROP FILTER PREDICATE ON Organizacion.ImpedimentoGobierno,
        DROP BLOCK PREDICATE ON Organizacion.ImpedimentoGobierno,
        DROP FILTER PREDICATE ON Organizacion.DeclaracionGobierno,
        DROP BLOCK PREDICATE ON Organizacion.DeclaracionGobierno,
        DROP FILTER PREDICATE ON Organizacion.DocumentoGobierno,
        DROP BLOCK PREDICATE ON Organizacion.DocumentoGobierno,
        DROP FILTER PREDICATE ON Organizacion.ParentescoGobierno,
        DROP BLOCK PREDICATE ON Organizacion.ParentescoGobierno;');
    DROP TABLE Organizacion.ImpedimentoGobierno;
    DROP TABLE Organizacion.DeclaracionGobierno;
    DROP TABLE Organizacion.DocumentoGobierno;
    DROP TABLE Organizacion.ParentescoGobierno;
    ALTER TABLE Organizacion.OrganoGobierno
        DROP CONSTRAINT CK_OrganoGobierno_Antiguedad, COLUMN AntiguedadMinimaAnios;
    ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion WITH (STATE = ON);
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
