-- multientidad: una-vez
/* Revierte las autorizaciones por segmento. Se niega si hay datos registrados. */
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
    THROW 57990, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Organizacion.AutorizacionOperacion', N'U') IS NOT NULL
BEGIN
    -- Con la politica activa ni dbo ve las filas sin contexto: se apaga para mirar
    ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion WITH (STATE = OFF);
    IF EXISTS (SELECT 1 FROM Organizacion.AutorizacionOperacion)
        THROW 57992, N'La reversion eliminaria autorizaciones registradas.', 1;
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        DROP FILTER PREDICATE ON Organizacion.AutorizacionOperacion,
        DROP BLOCK PREDICATE ON Organizacion.AutorizacionOperacion;');
    DROP TABLE Organizacion.AutorizacionOperacion;
    ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion WITH (STATE = ON);
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
