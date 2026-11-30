/* E2-01. Account 59 requires an authorized fiscal-close producer. */
CREATE OR ALTER TRIGGER Contabilidad.trg_MovimientosContables_CierreEjercicio
ON Contabilidad.MovimientosContables AFTER INSERT, UPDATE AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (
        SELECT 1
        FROM inserted i
        JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = i.IdCuentaContable
        WHERE c.CodigoCuenta = '59'
    )
        THROW 56327, N'Cuenta reservada para el cierre autorizado del ejercicio.', 1;

    IF EXISTS (
        SELECT 1
        FROM inserted i
        JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = i.IdCuentaContable
        WHERE LEN(c.CodigoCuenta) NOT IN (4, 6, 8, 10)
    )
        THROW 56328, N'Nivel no habilitado para imputación contable.', 1;

    -- Las guardas de imputación existentes se ejecutan en INSERT. Un UPDATE
    -- también debe respetar la cuenta de destino y los asientos cerrados.
    IF EXISTS (SELECT 1 FROM deleted)
    BEGIN
        IF EXISTS (
            SELECT 1
            FROM Contabilidad.AsientoContable a
            WHERE a.Estado IN ('CONTABILIZADO', 'REVERSADO', 'ANULADO')
              AND (EXISTS (SELECT 1 FROM deleted d WHERE d.IdAsientoContable = a.IdAsientoContable)
                OR EXISTS (SELECT 1 FROM inserted i WHERE i.IdAsientoContable = a.IdAsientoContable))
        )
            THROW 56009, N'No se pueden modificar líneas de un asiento contabilizado, reversado o anulado.', 1;

        IF EXISTS (
            SELECT 1
            FROM inserted i
            JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = i.IdCuentaContable
            WHERE c.Estado = 0 OR (
                (c.EsImputable = 0 OR EXISTS (
                    SELECT 1 FROM Contabilidad.CuentasContables h
                    WHERE h.IdCuentaSuperior = c.IdCuentaContable
                )) AND E201.fn_LineaAutorizada(i.IdAsientoContable, i.IdCuentaContable, i.TipoMovimiento, i.Monto) = 0
            )
        )
            THROW 56008, N'Solo se puede registrar movimientos en cuentas terminales, imputables y activas.', 1;

        IF EXISTS (
            SELECT 1
            FROM inserted i
            JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = i.IdCuentaContable
            JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable = i.IdAsientoContable
            JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento = a.IdTipoAsiento
            WHERE c.SoloAutomatica = 1 AND t.EsManual = 1
              AND E201.fn_LineaAutorizada(i.IdAsientoContable, i.IdCuentaContable, i.TipoMovimiento, i.Monto) = 0
        )
            THROW 56312, N'Cuenta solo automática: asiento manual sin autorización de reclasificación.', 1;
    END;
END;
