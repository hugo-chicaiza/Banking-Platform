/* Reversa de E10: solo elimina la tabla de solicitudes si está vacía (no toca ATM.*). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57610,'Falta confirmar la base destino de E10.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57610,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'ATM.SolicitudEfectivoATM',N'U') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM ATM.SolicitudEfectivoATM) THROW 57612,'Hay solicitudes de efectivo registradas.',1;
    DROP TABLE ATM.SolicitudEfectivoATM;
END;
/* El prefijo 'ATM' del comprobante se conserva: puede haber transacciones numeradas con él. */
COMMIT TRANSACTION;
