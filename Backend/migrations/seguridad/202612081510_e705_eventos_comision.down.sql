/* Reversa de 202612081510 (solo fuera de producción). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57962, 'Confirme la base destino de E7-05.', 1;
DELETE FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('TRX_COMISION_COBRADA', 'TRX_COMISION_EXONERADA');
