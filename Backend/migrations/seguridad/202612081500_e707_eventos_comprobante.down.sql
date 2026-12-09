/* Reversa de 202612081500 (solo fuera de producción). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57961, 'Confirme la base destino de E7-07.', 1;
DELETE FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('TRX_COMPROBANTE_IMPRESO', 'TRX_COMPROBANTE_REIMPRESO');
