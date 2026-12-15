/* Reversión de 202612161010 (solo fuera de producción). Si la regla ya se aplicó a
   transacciones (FK_E705_Regla) no se borra: se desactiva para conservar la trazabilidad. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57353, N'Confirme la base destino de E7-05.', 1;
IF COL_LENGTH(N'Transacciones.ExoneracionComision', N'Codigo') IS NULL
    RETURN;
BEGIN TRANSACTION;
EXEC(N'IF EXISTS (SELECT 1 FROM Transacciones.TransaccionComision t
        JOIN Transacciones.ExoneracionComision e ON e.IdExoneracion = t.IdExoneracion
        WHERE e.Codigo = ''ATM-PROPIO-RET'')
        UPDATE Transacciones.ExoneracionComision SET Estado = ''I'' WHERE Codigo = ''ATM-PROPIO-RET'';
    ELSE DELETE Transacciones.ExoneracionComision WHERE Codigo = ''ATM-PROPIO-RET'';');
COMMIT;
