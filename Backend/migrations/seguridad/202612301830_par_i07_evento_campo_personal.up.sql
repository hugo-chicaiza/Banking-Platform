-- multientidad: una-vez
SET XACT_ABORT ON;
IF DB_NAME()=N'SeguridadDB' AND SESSION_CONTEXT(N'migration_database') IS NULL
    EXEC sys.sp_set_session_context N'migration_database', N'SeguridadDB';
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57994, N'Confirme SeguridadDB como destino de PAR-I07.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57994, N'Falta el catálogo Auditoria.TipoEvento.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    DECLARE @codigo varchar(100) = 'PAR_CAMPO_PERSONAL_REVELADO';
    IF NOT EXISTS (
        SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
        WHERE CodigoEvento = @codigo
    )
        INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
        VALUES (@codigo, 'parametros', 'Sensible', 1);
    IF NOT EXISTS (
        SELECT 1 FROM Auditoria.TipoEvento WHERE CodigoEvento = @codigo
          AND Modulo = 'parametros' AND Severidad = 'Sensible'
          AND EnTransaccion = 1 AND Estado = 'A'
    )
        THROW 57994, N'El evento de campos personales tiene una definición incompatible.', 1;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
