/* Solo fuera de producción. Se niega si hay rechazos registrados (evidencia). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57464, 'Confirme la base destino de la reversion.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.RechazoVentanillaSinCuenta', N'U') IS NOT NULL
BEGIN
    EXEC(N'IF EXISTS (SELECT 1 FROM Transacciones.RechazoVentanillaSinCuenta WITH (TABLOCKX, HOLDLOCK))
        THROW 57465, ''La reversión perdería rechazos registrados.'', 1;');
    DROP TABLE Transacciones.RechazoVentanillaSinCuenta;
END;
COMMIT;
