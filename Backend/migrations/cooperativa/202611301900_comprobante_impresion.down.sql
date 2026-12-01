SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57340, 'Falta confirmar la base destino de E7-07.', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.ComprobanteImpresion', N'U') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM Transacciones.ComprobanteImpresion)
        THROW 57341, 'La reversión eliminaría un historial de impresiones.', 1;
    DROP TABLE Transacciones.ComprobanteImpresion;
END;
COMMIT;
