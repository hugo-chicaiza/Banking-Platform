-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 57980, N'Confirme CooperativaDB como destino.', 1;
IF OBJECT_ID(N'Canal.HorarioAtencion',N'U') IS NULL RETURN;

BEGIN TRY
    BEGIN TRANSACTION;
    IF (SELECT COUNT(*) FROM sys.security_predicates
        WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Canal')
          AND target_object_id=OBJECT_ID(N'Canal.HorarioAtencion') AND operation IS NULL
          AND predicate_type_desc IN ('FILTER','BLOCK'))<>2
        THROW 57981, N'Falta el aislamiento de HorarioAtencion.', 1;
    -- Dentro de la transacción se retiran los predicados de esta tabla antes de
    -- comprobar los registros de todas las entidades. Un rechazo restaura la política.
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Canal
        DROP FILTER PREDICATE ON Canal.HorarioAtencion,
        DROP BLOCK PREDICATE ON Canal.HorarioAtencion;');
    IF EXISTS (SELECT 1 FROM Canal.HorarioAtencion)
        THROW 57982, N'La reversión eliminaría horarios registrados.', 1;
    DROP TABLE Canal.HorarioAtencion;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
