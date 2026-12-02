CREATE OR ALTER PROCEDURE Contabilidad.usp_CerrarPeriodo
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
        THROW 51501, N'El período no existe en Contabilidad.PeriodoContable.', 1;
    IF EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable WHERE Anio = @Anio AND Mes = @Mes AND Estado = 'CERRADO')
        THROW 51502, N'El período ya está cerrado.', 1;
    SET @Desde = DATEFROMPARTS(@Anio, @Mes, 1);
    SET @Hasta = EOMONTH(@Desde);
    SELECT @PrimerCerrado = MIN(f.Fecha)
    FROM Contabilidad.CierreDiario AS c
    JOIN Contabilidad.FechaContable AS f ON f.IdFechaContable = c.IdFechaContable
    WHERE c.Estado = 'CERRADO';
    IF EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable AS p
               WHERE (p.Anio < @Anio OR (p.Anio = @Anio AND p.Mes < @Mes)) AND p.Estado = 'ABIERTO'
                 AND NOT EXISTS (SELECT 1 FROM Contabilidad.FechaContable AS f
                                 WHERE f.EsDiaContable = 1
                                   AND f.Fecha BETWEEN DATEFROMPARTS(p.Anio, p.Mes, 1) AND EOMONTH(DATEFROMPARTS(p.Anio, p.Mes, 1))
                                   AND (@PrimerCerrado IS NULL OR f.Fecha < @PrimerCerrado)))
        THROW 51503, N'Hay un mes anterior que sigue abierto: ciérrelo primero.', 1;
    IF NOT EXISTS (SELECT 1 FROM Contabilidad.FechaContable AS f
                   WHERE f.EsDiaContable = 1 AND f.Fecha BETWEEN @Desde AND @Hasta)
       OR EXISTS (SELECT 1 FROM Contabilidad.FechaContable AS f
                  WHERE f.EsDiaContable = 1 AND f.Fecha BETWEEN @Desde AND @Hasta
                    AND NOT EXISTS (SELECT 1 FROM Contabilidad.CierreDiario AS c
                                    WHERE c.IdFechaContable = f.IdFechaContable AND c.Estado = 'CERRADO'))
        THROW 51505, N'Hay días contables del mes sin cerrar: cierre primero cada día.', 1;
    IF EXISTS (SELECT 1 FROM Contabilidad.AsientoContable AS a
               WHERE YEAR(a.FechaAsiento) = @Anio AND MONTH(a.FechaAsiento) = @Mes
                 AND a.Estado IN ('BORRADOR', 'PENDIENTE_APROBACION'))
        THROW 51506, N'Hay asientos del mes en BORRADOR o PENDIENTE_APROBACION.', 1;
    IF EXISTS (SELECT 1 FROM Contabilidad.AsientoContable a
               OUTER APPLY (SELECT SUM(CASE WHEN m.TipoMovimiento = 'DEBITO' THEN m.Monto ELSE 0 END) AS Deb,
                                   SUM(CASE WHEN m.TipoMovimiento = 'CREDITO' THEN m.Monto ELSE 0 END) AS Cre
                            FROM Contabilidad.MovimientosContables m WHERE m.IdAsientoContable = a.IdAsientoContable) l
               WHERE YEAR(a.FechaAsiento) = @Anio AND MONTH(a.FechaAsiento) = @Mes AND a.Estado = 'CONTABILIZADO'
                 AND (ISNULL(l.Deb, 0) <> a.TotalDebito OR ISNULL(l.Cre, 0) <> a.TotalCredito))
        THROW 51504, N'Hay asientos contabilizados del mes que no cuadran con sus líneas.', 1;
    UPDATE Contabilidad.PeriodoContable
    SET Estado = 'CERRADO', FechaCierre = CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time' AS datetime2), CerradoPor = @CerradoPor
    WHERE Anio = @Anio AND Mes = @Mes;
    COMMIT TRANSACTION;
END;
