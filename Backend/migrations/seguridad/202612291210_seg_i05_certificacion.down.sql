-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58073, N'Confirme SeguridadDB como destino de la reversión de SEG-I05.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Seguridad.CampanaCertificacion', N'U') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM sys.security_predicates
               WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Seguridad')
                 AND target_object_id = OBJECT_ID(N'Seguridad.CampanaCertificacion'))
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
            DROP FILTER PREDICATE ON Seguridad.CampanaCertificacion,
            DROP BLOCK PREDICATE ON Seguridad.CampanaCertificacion,
            DROP FILTER PREDICATE ON Seguridad.AccesoPorCertificar,
            DROP BLOCK PREDICATE ON Seguridad.AccesoPorCertificar;');
    IF EXISTS (SELECT 1 FROM Seguridad.CampanaCertificacion WITH (TABLOCKX, HOLDLOCK))
        THROW 58075, N'La reversión eliminaría campañas o evidencia de certificación.', 1;
    DROP TABLE Seguridad.AccesoPorCertificar, Seguridad.CampanaCertificacion;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
