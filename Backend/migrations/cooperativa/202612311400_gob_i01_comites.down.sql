-- multientidad: una-vez
/* Revierte los comites. Se niega si hay datos registrados. Repetible. */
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
    THROW 58290, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Organizacion.ComiteGobierno', N'U') IS NOT NULL
BEGIN
    -- Con la politica activa ni dbo ve las filas sin contexto: se apaga para mirar.
    -- Todo integrante e incompatible cuelga de un comite.
    ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion WITH (STATE = OFF);
    IF EXISTS (SELECT 1 FROM Organizacion.ComiteGobierno WITH (UPDLOCK, HOLDLOCK))
        THROW 58293, N'La reversion eliminaria comites registrados.', 1;
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        DROP FILTER PREDICATE ON Organizacion.IntegranteComite,
        DROP BLOCK PREDICATE ON Organizacion.IntegranteComite,
        DROP FILTER PREDICATE ON Organizacion.ComiteIncompatible,
        DROP BLOCK PREDICATE ON Organizacion.ComiteIncompatible,
        DROP FILTER PREDICATE ON Organizacion.ComiteGobierno,
        DROP BLOCK PREDICATE ON Organizacion.ComiteGobierno;');
    DROP TABLE Organizacion.IntegranteComite;
    DROP TABLE Organizacion.ComiteIncompatible;
    DROP TABLE Organizacion.ComiteGobierno;
    ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion WITH (STATE = ON);
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
