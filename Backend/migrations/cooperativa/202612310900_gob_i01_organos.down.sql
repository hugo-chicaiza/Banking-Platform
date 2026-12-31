-- multientidad: una-vez
/* Revierte los organos de gobierno. Se niega si hay datos registrados. Repetible. */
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
    THROW 58280, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Organizacion.OrganoGobierno', N'U') IS NOT NULL
BEGIN
    -- Con la politica activa ni dbo ve las filas sin contexto: se apaga para mirar.
    -- Todo miembro y toda dignidad cuelgan de un organo.
    ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion WITH (STATE = OFF);
    IF EXISTS (SELECT 1 FROM Organizacion.OrganoGobierno WITH (UPDLOCK, HOLDLOCK))
        THROW 58283, N'La reversion eliminaria organos registrados.', 1;
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        DROP FILTER PREDICATE ON Organizacion.DignidadGobierno,
        DROP BLOCK PREDICATE ON Organizacion.DignidadGobierno,
        DROP FILTER PREDICATE ON Organizacion.MiembroGobierno,
        DROP BLOCK PREDICATE ON Organizacion.MiembroGobierno,
        DROP FILTER PREDICATE ON Organizacion.OrganoGobierno,
        DROP BLOCK PREDICATE ON Organizacion.OrganoGobierno;');
    DROP TABLE Organizacion.DignidadGobierno;
    DROP TABLE Organizacion.MiembroGobierno;
    DROP TABLE Organizacion.OrganoGobierno;
    ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion WITH (STATE = ON);
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
