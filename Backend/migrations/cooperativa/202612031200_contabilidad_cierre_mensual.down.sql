/* E4-07 (#385) · Revierte el cierre mensual a la versión anterior de
   usp_CerrarPeriodo y trg_PeriodoContable_Cierre (sin cierres diarios ni 51505/51506/56013).
   Los meses ya cerrados siguen cerrados: un mes cerrado no se reabre (56001). */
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
/* CO-03: cierra un mes. Antes verifica que no queden asientos en BORRADOR o PENDIENTE_APROBACION
   y que todos los asientos contabilizados del mes cuadren con sus líneas. */
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    IF NOT EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable WHERE Anio = @Anio AND Mes = @Mes)
        THROW 51501, N''El período no existe en Contabilidad.PeriodoContable.'', 1;
    IF EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable WHERE Anio = @Anio AND Mes = @Mes AND Estado = ''CERRADO'')
        THROW 51502, N''El período ya está cerrado.'', 1;
    IF EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable WHERE (Anio < @Anio OR (Anio = @Anio AND Mes < @Mes)) AND Estado = ''ABIERTO''
               AND EXISTS (SELECT 1 FROM Contabilidad.AsientoContable a WHERE YEAR(a.FechaAsiento) = Anio AND MONTH(a.FechaAsiento) = Mes))
        THROW 51503, N''Hay un mes anterior con asientos que sigue abierto: ciérrelo primero.'', 1;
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
END;';

EXEC sys.sp_executesql N'CREATE OR ALTER TRIGGER Contabilidad.trg_PeriodoContable_Cierre
        ON Contabilidad.PeriodoContable
        AFTER UPDATE, DELETE
        AS
        /* Un mes cerrado no se reabre ni se borra. Para cerrar un mes no puede haber
           asientos en BORRADOR o PENDIENTE_APROBACION en ese mes. */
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
        END;';

COMMIT TRANSACTION;
