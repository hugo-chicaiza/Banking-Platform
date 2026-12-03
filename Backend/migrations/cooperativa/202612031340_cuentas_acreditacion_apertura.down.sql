SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57508, 'Falta confirmar la base destino de acreditacion de apertura.', 1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Cuentas.CuentaAutorizado WITH (TABLOCKX, HOLDLOCK)
    WHERE IdVersionRepresentacion IS NOT NULL
)
    THROW 57508, 'La reversion eliminaria evidencia de apertura registrada.', 1;
ALTER TABLE Cuentas.CuentaAutorizado
    DROP CONSTRAINT FK_CuentaAutorizado_Representacion, CK_CuentaAutorizado_Acreditacion;
ALTER TABLE Cuentas.CuentaAutorizado
    DROP COLUMN IdVersionRepresentacion, ReferenciaAcreditacionApertura;
COMMIT TRANSACTION;
