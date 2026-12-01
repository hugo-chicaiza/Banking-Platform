SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57441, 'Confirme la base destino de E7-01.', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.ReintentoVentanilla', N'U') IS NOT NULL
BEGIN
    EXEC(N'IF EXISTS (SELECT 1 FROM Transacciones.ReintentoVentanilla WITH (TABLOCKX, HOLDLOCK))
        THROW 57442, ''La reversión perdería comprobantes de reintento.'', 1;');
    DROP TABLE Transacciones.ReintentoVentanilla;
END;
COMMIT;
