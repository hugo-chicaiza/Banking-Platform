/* E4-07 (#385) · Cierre mensual: las reglas también en la base.
   - Contabilidad.usp_CerrarPeriodo (CREATE OR ALTER, misma firma). Conserva 51501, 51502
     y 51504 del procedimiento vigente (CO-03) y su UPDATE; cambia y agrega:
       51503 (cambia): un mes anterior ABIERTO bloquea, salvo los anteriores al sistema
             (con días contables previos al primer día cerrado: nunca se podrán cerrar).
             Antes solo bloqueaba si el mes anterior tenía asientos.
       51505 (nueva): un día contable del mes sin fila CERRADO en CierreDiario, o un mes
             sin días contables en el calendario.
       51506 (nueva): asientos del mes en BORRADOR o PENDIENTE_APROBACION (antes solo lo
             detenía el trigger, con 56002).
     Bloquea la fila del período (UPDLOCK, HOLDLOCK) y corre en su propia transacción,
     anidada si el llamador ya abrió una (la aprobación de E0-08).
   - Contabilidad.trg_PeriodoContable_Cierre (CREATE OR ALTER). Conserva 56001 y 56002 y
     agrega 56013: ningún UPDATE pasa un mes a CERRADO con días contables sin cerrar.
   Un solo lote y una transacción; procedimiento y trigger con sp_executesql (deben ser
   la primera sentencia de su lote). Idempotente. Revertir: .down.sql (deja la versión
   anterior de ambos). */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57890, 'Confirme la base destino (cierre mensual E4-07).', 1;
IF OBJECT_ID(N'Contabilidad.PeriodoContable', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.FechaContable', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.CierreDiario', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.AsientoContable', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.MovimientosContables', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.usp_CerrarPeriodo', N'P') IS NULL
   OR OBJECT_ID(N'Contabilidad.trg_PeriodoContable_Cierre', N'TR') IS NULL
    THROW 57890, 'Faltan los periodos, el calendario, CierreDiario (E4-06), los asientos o el cierre vigente.', 1;

BEGIN TRANSACTION;

EXEC sys.sp_executesql N'CREATE OR ALTER PROCEDURE Contabilidad.usp_CerrarPeriodo
    @Anio smallint, @Mes tinyint, @CerradoPor int
AS
/* CO-03 y E4-07 (#385): cierra un mes. Verifica, en este orden:
   51501 el período existe; 51502 no está cerrado;
   51503 ningún mes anterior sigue abierto, salvo los anteriores al sistema (tienen días
         contables previos al primer día cerrado: nunca se podrán cerrar);
   51505 cada día contable del mes tiene fila CERRADO en Contabilidad.CierreDiario;
   51506 no quedan asientos del mes en BORRADOR o PENDIENTE_APROBACION;
   51504 los asientos contabilizados del mes cuadran con sus líneas.
   Bloquea la fila del período hasta el final de su transacción (anidada si el llamador
   ya abrió una). trg_PeriodoContable_Cierre repite 56002 y 56013 para cualquier UPDATE. */
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    DECLARE @Desde date, @Hasta date, @PrimerCerrado date;
    BEGIN TRANSACTION;
    IF NOT EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable WITH (UPDLOCK, HOLDLOCK) WHERE Anio = @Anio AND Mes = @Mes)
        THROW 51501, N''El período no existe en Contabilidad.PeriodoContable.'', 1;
    IF EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable WHERE Anio = @Anio AND Mes = @Mes AND Estado = ''CERRADO'')
        THROW 51502, N''El período ya está cerrado.'', 1;
    SET @Desde = DATEFROMPARTS(@Anio, @Mes, 1);
    SET @Hasta = EOMONTH(@Desde);
    SELECT @PrimerCerrado = MIN(f.Fecha)
    FROM Contabilidad.CierreDiario AS c
    JOIN Contabilidad.FechaContable AS f ON f.IdFechaContable = c.IdFechaContable
    WHERE c.Estado = ''CERRADO'';
    IF EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable AS p
               WHERE (p.Anio < @Anio OR (p.Anio = @Anio AND p.Mes < @Mes)) AND p.Estado = ''ABIERTO''
                 AND NOT EXISTS (SELECT 1 FROM Contabilidad.FechaContable AS f
                                 WHERE f.EsDiaContable = 1
                                   AND f.Fecha BETWEEN DATEFROMPARTS(p.Anio, p.Mes, 1) AND EOMONTH(DATEFROMPARTS(p.Anio, p.Mes, 1))
                                   AND (@PrimerCerrado IS NULL OR f.Fecha < @PrimerCerrado)))
        THROW 51503, N''Hay un mes anterior que sigue abierto: ciérrelo primero.'', 1;
    IF NOT EXISTS (SELECT 1 FROM Contabilidad.FechaContable AS f
                   WHERE f.EsDiaContable = 1 AND f.Fecha BETWEEN @Desde AND @Hasta)
       OR EXISTS (SELECT 1 FROM Contabilidad.FechaContable AS f
                  WHERE f.EsDiaContable = 1 AND f.Fecha BETWEEN @Desde AND @Hasta
                    AND NOT EXISTS (SELECT 1 FROM Contabilidad.CierreDiario AS c
                                    WHERE c.IdFechaContable = f.IdFechaContable AND c.Estado = ''CERRADO''))
        THROW 51505, N''Hay días contables del mes sin cerrar: cierre primero cada día.'', 1;
    IF EXISTS (SELECT 1 FROM Contabilidad.AsientoContable AS a
               WHERE YEAR(a.FechaAsiento) = @Anio AND MONTH(a.FechaAsiento) = @Mes
                 AND a.Estado IN (''BORRADOR'', ''PENDIENTE_APROBACION''))
        THROW 51506, N''Hay asientos del mes en BORRADOR o PENDIENTE_APROBACION.'', 1;
    IF EXISTS (SELECT 1 FROM Contabilidad.AsientoContable a
               OUTER APPLY (SELECT SUM(CASE WHEN m.TipoMovimiento = ''DEBITO'' THEN m.Monto ELSE 0 END) AS Deb,
                                   SUM(CASE WHEN m.TipoMovimiento = ''CREDITO'' THEN m.Monto ELSE 0 END) AS Cre
                            FROM Contabilidad.MovimientosContables m WHERE m.IdAsientoContable = a.IdAsientoContable) l
               WHERE YEAR(a.FechaAsiento) = @Anio AND MONTH(a.FechaAsiento) = @Mes AND a.Estado = ''CONTABILIZADO''
                 AND (ISNULL(l.Deb, 0) <> a.TotalDebito OR ISNULL(l.Cre, 0) <> a.TotalCredito))
        THROW 51504, N''Hay asientos contabilizados del mes que no cuadran con sus líneas.'', 1;
    UPDATE Contabilidad.PeriodoContable
    SET Estado = ''CERRADO'', FechaCierre = CAST(SYSDATETIMEOFFSET() AT TIME ZONE ''SA Pacific Standard Time'' AS datetime2), CerradoPor = @CerradoPor
    WHERE Anio = @Anio AND Mes = @Mes;
    COMMIT TRANSACTION;
END;';

EXEC sys.sp_executesql N'CREATE OR ALTER TRIGGER Contabilidad.trg_PeriodoContable_Cierre
        ON Contabilidad.PeriodoContable
        AFTER UPDATE, DELETE
        AS
        /* Un mes cerrado no se reabre ni se borra. Para cerrar un mes no puede haber
           asientos en BORRADOR o PENDIENTE_APROBACION en ese mes.
           E4-07 (#385): ni días contables sin fila CERRADO en Contabilidad.CierreDiario. */
        BEGIN
            SET NOCOUNT ON;
            IF EXISTS (SELECT 1 FROM deleted d LEFT JOIN inserted i ON i.IdPeriodoContable = d.IdPeriodoContable
                       WHERE d.Estado = ''CERRADO'' AND (i.IdPeriodoContable IS NULL OR i.Estado <> ''CERRADO''))
                THROW 56001, N''Un período contable cerrado no se puede reabrir ni eliminar.'', 1;
            IF EXISTS (SELECT 1 FROM inserted i JOIN deleted d ON d.IdPeriodoContable = i.IdPeriodoContable
                       JOIN Contabilidad.AsientoContable a ON YEAR(a.FechaAsiento) = i.Anio AND MONTH(a.FechaAsiento) = i.Mes
                       WHERE i.Estado = ''CERRADO'' AND d.Estado = ''ABIERTO''
                         AND a.Estado IN (''BORRADOR'',''PENDIENTE_APROBACION''))
                THROW 56002, N''No se puede cerrar el mes: hay asientos en BORRADOR o PENDIENTE_APROBACION.'', 1;
            IF EXISTS (SELECT 1 FROM inserted i JOIN deleted d ON d.IdPeriodoContable = i.IdPeriodoContable
                       WHERE i.Estado = ''CERRADO'' AND d.Estado = ''ABIERTO''
                         AND (NOT EXISTS (SELECT 1 FROM Contabilidad.FechaContable f
                                          WHERE f.EsDiaContable = 1 AND YEAR(f.Fecha) = i.Anio AND MONTH(f.Fecha) = i.Mes)
                              OR EXISTS (SELECT 1 FROM Contabilidad.FechaContable f
                                         WHERE f.EsDiaContable = 1 AND YEAR(f.Fecha) = i.Anio AND MONTH(f.Fecha) = i.Mes
                                           AND NOT EXISTS (SELECT 1 FROM Contabilidad.CierreDiario c
                                                           WHERE c.IdFechaContable = f.IdFechaContable AND c.Estado = ''CERRADO''))))
                THROW 56013, N''No se puede cerrar el mes: hay días contables sin cerrar.'', 1;
        END;';

COMMIT TRANSACTION;
