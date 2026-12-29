-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57986, N'Confirme SeguridadDB como destino de PAR-I07.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57986, N'Falta el catálogo Auditoria.TipoEvento.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    DECLARE @codigo varchar(100) = 'TRX_COMPROBANTE_ENVIO_SIMULADO';
    IF NOT EXISTS (
        SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
        WHERE CodigoEvento = @codigo
    )
        INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
        VALUES ('TRX_COMPROBANTE_ENVIO_SIMULADO', 'transacciones', 'Sensible', 1);
    IF NOT EXISTS (
        SELECT 1 FROM Auditoria.TipoEvento WHERE CodigoEvento = @codigo
          AND Modulo = 'transacciones' AND Severidad = 'Sensible'
          AND EnTransaccion = 1 AND Estado = 'A'
    )
        THROW 57986, N'El evento existente no coincide con el contrato de auditoría.', 1;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
