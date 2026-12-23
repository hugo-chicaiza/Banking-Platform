SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 56115, N'Confirme la base cooperativa para proteger el vínculo contable.', 1;
IF COL_LENGTH(N'Contabilidad.AsientoContable', N'IdTransaccion') IS NULL
    OR OBJECT_ID(N'Contabilidad.CierreDiario', N'U') IS NULL
    THROW 56115, N'Faltan el vínculo de transacción o el cierre diario.', 1;

BEGIN TRANSACTION;
EXEC sys.sp_executesql N'
CREATE OR ALTER TRIGGER Contabilidad.trg_AsientoContable_VinculoDiaCerrado
ON Contabilidad.AsientoContable
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;
    IF NOT UPDATE(IdTransaccion) RETURN;

    IF EXISTS (
        SELECT 1
        FROM deleted AS d
        JOIN inserted AS i ON i.IdAsientoContable=d.IdAsientoContable
        JOIN Contabilidad.CierreDiario AS c WITH (HOLDLOCK)
            ON c.IdFechaContable=d.IdFechaContable
        WHERE c.Estado IN (''EN_CIERRE'',''CERRADO'')
          AND EXISTS (SELECT d.IdTransaccion EXCEPT SELECT i.IdTransaccion)
    )
        THROW 56115, N''El vínculo de un asiento de día cerrado no se modifica.'', 1;
END;';
COMMIT TRANSACTION;
