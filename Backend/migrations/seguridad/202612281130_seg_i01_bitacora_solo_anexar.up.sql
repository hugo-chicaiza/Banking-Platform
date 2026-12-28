-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino de SEG-I01.', 1;
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NULL
    THROW 57953, N'SEG-I01 requiere el rol multientidad_aplicacion.', 1;

BEGIN TRANSACTION;
IF DATABASE_PRINCIPAL_ID(N'auditoria_solo_anexar') IS NULL
    CREATE ROLE auditoria_solo_anexar AUTHORIZATION dbo;

DENY ALTER, UPDATE, DELETE ON OBJECT::Auditoria.Auditoria TO auditoria_solo_anexar;
DENY ALTER, UPDATE, DELETE ON OBJECT::Auditoria.EventoDetalle TO auditoria_solo_anexar;
DENY ALTER, UPDATE, DELETE ON OBJECT::Auditoria.AuditoriaArchivo TO auditoria_solo_anexar;
DENY ALTER, UPDATE, DELETE ON OBJECT::Auditoria.EventoDetalleArchivo TO auditoria_solo_anexar;
DENY ALTER, UPDATE, DELETE ON OBJECT::Auditoria.VerificacionIntegridad TO auditoria_solo_anexar;

-- El dueño común de las tablas y del procedimiento permite al trabajador ejecutar el
-- traslado completo. Las escrituras directas conservan la denegación y los disparadores.
EXEC sys.sp_executesql N'
CREATE OR ALTER PROCEDURE Auditoria.usp_ArchivarLote @Lote int, @Corte datetime2
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    DECLARE @Entidad smallint = CONVERT(smallint, SESSION_CONTEXT(N''IdEntidad''));
    IF @Entidad IS NULL OR @Lote IS NULL OR @Lote NOT BETWEEN 1 AND 1000
       OR @Corte IS NULL OR @Corte > DATEADD(month, -3, SYSUTCDATETIME())
        THROW 57954, N''El lote de archivo o su contexto no son válidos.'', 1;

    DECLARE @TransaccionPropia bit = CASE WHEN @@TRANCOUNT = 0 THEN 1 ELSE 0 END;
    DECLARE @ids TABLE (AuditoriaID int PRIMARY KEY);
    BEGIN TRY
        IF @TransaccionPropia = 1 BEGIN TRANSACTION;
        INSERT @ids
            SELECT TOP (@Lote) AuditoriaID FROM Auditoria.Auditoria WITH (UPDLOCK, HOLDLOCK)
            WHERE IdEntidad = @Entidad
              AND COALESCE(FechaHoraUTC, DATEADD(hour, 5, CONVERT(datetime2, FechaHora))) < @Corte
            ORDER BY AuditoriaID;
        EXEC sys.sp_set_session_context @key = N''auditoria_archivo'', @value = 1;
        INSERT Auditoria.AuditoriaArchivo (
            IdEntidad, AuditoriaID, UsuarioID, NombreAccion, TablaAfectada, IDRegistro,
            FechaHora, DireccionIP, Descripcion, Resultado, RolesWorkOS, IdEvento, CodigoEvento,
            FechaHoraUTC, IdAgencia, IdSesion, Canal, IdCorrelacion, TipoObjetivo, IdObjetivo,
            Cambios, FormatoAnterior, Secuencia, HashAnterior, Hash)
        SELECT a.IdEntidad, a.AuditoriaID, a.UsuarioID, a.NombreAccion, a.TablaAfectada,
               a.IDRegistro, a.FechaHora, a.DireccionIP, a.Descripcion, a.Resultado,
               a.RolesWorkOS, a.IdEvento, a.CodigoEvento, a.FechaHoraUTC, a.IdAgencia,
               a.IdSesion, a.Canal, a.IdCorrelacion, a.TipoObjetivo, a.IdObjetivo,
               a.Cambios, a.FormatoAnterior, a.Secuencia, a.HashAnterior, a.Hash
        FROM Auditoria.Auditoria AS a JOIN @ids AS i ON i.AuditoriaID = a.AuditoriaID
        WHERE a.IdEntidad = @Entidad;
        INSERT Auditoria.EventoDetalleArchivo (
            IdEntidad, IdEvento, AuditoriaID, CodigoEvento, Contenido, FechaHoraUTC)
        SELECT d.IdEntidad, d.IdEvento, d.AuditoriaID, d.CodigoEvento, d.Contenido, d.FechaHoraUTC
        FROM Auditoria.EventoDetalle AS d JOIN @ids AS i ON i.AuditoriaID = d.AuditoriaID
        WHERE d.IdEntidad = @Entidad;
        DELETE d FROM Auditoria.EventoDetalle AS d JOIN @ids AS i ON i.AuditoriaID = d.AuditoriaID
        WHERE d.IdEntidad = @Entidad;
        DELETE a FROM Auditoria.Auditoria AS a JOIN @ids AS i ON i.AuditoriaID = a.AuditoriaID
        WHERE a.IdEntidad = @Entidad;
        EXEC sys.sp_set_session_context @key = N''auditoria_archivo'', @value = NULL;
        IF @TransaccionPropia = 1 COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        EXEC sys.sp_set_session_context @key = N''auditoria_archivo'', @value = NULL;
        IF @TransaccionPropia = 1 AND XACT_STATE() <> 0 ROLLBACK TRANSACTION;
        THROW;
    END CATCH;
    SELECT COUNT(*) FROM @ids;
END;';
GRANT EXECUTE ON OBJECT::Auditoria.usp_ArchivarLote TO auditoria_solo_anexar;

IF NOT EXISTS (
    SELECT 1 FROM sys.database_role_members
    WHERE role_principal_id = DATABASE_PRINCIPAL_ID(N'auditoria_solo_anexar')
      AND member_principal_id = DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion')
)
    ALTER ROLE auditoria_solo_anexar ADD MEMBER multientidad_aplicacion;
COMMIT TRANSACTION;
