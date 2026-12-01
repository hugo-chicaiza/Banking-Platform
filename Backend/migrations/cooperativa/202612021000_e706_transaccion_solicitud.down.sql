SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF COL_LENGTH(N'Transacciones.Transaccion',N'IdSolicitud') IS NOT NULL
BEGIN
    EXEC(N'IF EXISTS (SELECT 1 FROM Transacciones.Transaccion WHERE IdSolicitud IS NOT NULL)
          THROW 57490, ''La reversion perderia evidencia de aprobaciones monetarias.'', 1;');
    DROP INDEX IF EXISTS UX_E706_TransaccionSolicitud ON Transacciones.Transaccion;
    ALTER TABLE Transacciones.Transaccion DROP COLUMN IdSolicitud;
END;
COMMIT;
