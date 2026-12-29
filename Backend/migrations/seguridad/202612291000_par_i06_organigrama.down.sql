-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58060, N'Confirme SeguridadDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Organizacion.Unidad', N'U') IS NOT NULL
BEGIN
    IF OBJECT_ID(N'Aislamiento.Entidad_Organizacion') IS NOT NULL
       AND EXISTS (SELECT 1 FROM sys.security_predicates
                   WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Organizacion')
                     AND target_object_id = OBJECT_ID(N'Organizacion.Unidad'))
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
            DROP FILTER PREDICATE ON Organizacion.Unidad, DROP BLOCK PREDICATE ON Organizacion.Unidad,
            DROP FILTER PREDICATE ON Organizacion.Cargo, DROP BLOCK PREDICATE ON Organizacion.Cargo,
            DROP FILTER PREDICATE ON Organizacion.Ocupacion, DROP BLOCK PREDICATE ON Organizacion.Ocupacion,
            DROP FILTER PREDICATE ON Organizacion.Encargo, DROP BLOCK PREDICATE ON Organizacion.Encargo;');
    IF EXISTS (SELECT 1 FROM Organizacion.Unidad WITH (TABLOCKX, HOLDLOCK))
        OR EXISTS (SELECT 1 FROM Organizacion.Encargo WITH (TABLOCKX, HOLDLOCK))
        THROW 58066, N'La reversion eliminaria el historial del organigrama.', 1;
    IF OBJECT_ID(N'Seguridad.FK_SolicitudAprobacion_Encargo', N'F') IS NOT NULL
        ALTER TABLE Seguridad.SolicitudAprobacion DROP CONSTRAINT FK_SolicitudAprobacion_Encargo;
    IF COL_LENGTH(N'Seguridad.SolicitudAprobacion', N'IdEncargo') IS NOT NULL
        ALTER TABLE Seguridad.SolicitudAprobacion DROP COLUMN IdEncargo;
    DROP TABLE Organizacion.Encargo, Organizacion.Ocupacion, Organizacion.Cargo, Organizacion.Unidad;
END;
IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UQ_Usuarios_EntidadUsuario'
           AND object_id = OBJECT_ID(N'Organizacion.Usuarios'))
    DROP INDEX UQ_Usuarios_EntidadUsuario ON Organizacion.Usuarios;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
