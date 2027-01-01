-- multientidad: una-vez
/* Retiro del corte contable E2-01: SeguridadDB. Desactiva CON-CORTE-E201 en la cola de
   aprobaciones; las solicitudes historicas se conservan. No aplicar con una en curso.
   Repetible. Reversion: .down.sql. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57977, N'Confirme la base de seguridad.', 1;

-- SolicitudAprobacion esta aislada por entidad: se mira una por una y se repone el contexto
DECLARE @previo sql_variant = SESSION_CONTEXT(N'IdEntidad'), @e smallint, @en_curso bit = 0;

BEGIN TRY
BEGIN TRANSACTION;
DECLARE entidades CURSOR LOCAL STATIC FOR
    SELECT IdEntidad FROM Organizacion.Entidad ORDER BY IdEntidad;
OPEN entidades;
FETCH NEXT FROM entidades INTO @e;
WHILE @@FETCH_STATUS = 0
BEGIN
    EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = @e;
    IF EXISTS (SELECT 1 FROM Seguridad.SolicitudAprobacion WITH (UPDLOCK, HOLDLOCK)
               WHERE CodigoTransaccion = 'CON-CORTE-E201' AND EnCurso = 1)
        SET @en_curso = 1;
    FETCH NEXT FROM entidades INTO @e;
END;
CLOSE entidades;
DEALLOCATE entidades;
EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = @previo;
IF @en_curso = 1
    THROW 57978, N'Hay solicitudes del corte E2-01 en curso: resuelvalas antes.', 1;
UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'I'
WHERE CodigoTransaccion = 'CON-CORTE-E201' AND Estado = 'A';
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    -- El contexto no se revierte con la transaccion
    EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = @previo;
    THROW;
END CATCH;
