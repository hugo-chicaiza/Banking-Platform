/* Solo fuera de producción. Se niega si el contador diario ya numeró operaciones. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57460, 'Confirme la base destino de la reversion.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.SecuenciaDiaria', N'U') IS NOT NULL
BEGIN
    EXEC(N'IF EXISTS (SELECT 1 FROM Transacciones.SecuenciaDiaria WITH (TABLOCKX, HOLDLOCK))
        THROW 57461, ''La reversión perdería el contador diario en uso.'', 1;');
    DROP TABLE Transacciones.SecuenciaDiaria;
END;
COMMIT;
