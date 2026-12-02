CREATE OR ALTER TRIGGER Contabilidad.trg_PeriodoContable_Cierre
        ON Contabilidad.PeriodoContable
        AFTER UPDATE, DELETE
        AS
        /* Un mes cerrado no se reabre ni se borra. Para cerrar un mes no puede haber
           asientos en BORRADOR o PENDIENTE_APROBACION en ese mes.
           E4-07 (#385): ni días contables sin fila CERRADO en Contabilidad.CierreDiario. */
        BEGIN
            SET NOCOUNT ON;
            IF EXISTS (SELECT 1 FROM deleted d LEFT JOIN inserted i ON i.IdPeriodoContable = d.IdPeriodoContable
                       WHERE d.Estado = 'CERRADO' AND (i.IdPeriodoContable IS NULL OR i.Estado <> 'CERRADO'))
                THROW 56001, N'Un período contable cerrado no se puede reabrir ni eliminar.', 1;
            IF EXISTS (SELECT 1 FROM inserted i JOIN deleted d ON d.IdPeriodoContable = i.IdPeriodoContable
                       JOIN Contabilidad.AsientoContable a ON YEAR(a.FechaAsiento) = i.Anio AND MONTH(a.FechaAsiento) = i.Mes
                       WHERE i.Estado = 'CERRADO' AND d.Estado = 'ABIERTO'
                         AND a.Estado IN ('BORRADOR','PENDIENTE_APROBACION'))
                THROW 56002, N'No se puede cerrar el mes: hay asientos en BORRADOR o PENDIENTE_APROBACION.', 1;
            IF EXISTS (SELECT 1 FROM inserted i JOIN deleted d ON d.IdPeriodoContable = i.IdPeriodoContable
                       WHERE i.Estado = 'CERRADO' AND d.Estado = 'ABIERTO'
                         AND (NOT EXISTS (SELECT 1 FROM Contabilidad.FechaContable f
                                          WHERE f.EsDiaContable = 1 AND YEAR(f.Fecha) = i.Anio AND MONTH(f.Fecha) = i.Mes)
                              OR EXISTS (SELECT 1 FROM Contabilidad.FechaContable f
                                         WHERE f.EsDiaContable = 1 AND YEAR(f.Fecha) = i.Anio AND MONTH(f.Fecha) = i.Mes
                                           AND NOT EXISTS (SELECT 1 FROM Contabilidad.CierreDiario c
                                                           WHERE c.IdFechaContable = f.IdFechaContable AND c.Estado = 'CERRADO'))))
                THROW 56013, N'No se puede cerrar el mes: hay días contables sin cerrar.', 1;
        END;
