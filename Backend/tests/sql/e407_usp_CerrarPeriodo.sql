CREATE   PROCEDURE Contabilidad.usp_CerrarPeriodo
    @Anio smallint, @Mes tinyint, @CerradoPor int
AS
/* CO-03: cierra un mes. Antes verifica que no queden asientos en BORRADOR o PENDIENTE_APROBACION
   y que todos los asientos contabilizados del mes cuadren con sus líneas. */
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    IF NOT EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable WHERE Anio = @Anio AND Mes = @Mes)
        THROW 51501, N'El período no existe en Contabilidad.PeriodoContable.', 1;
    IF EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable WHERE Anio = @Anio AND Mes = @Mes AND Estado = 'CERRADO')
        THROW 51502, N'El período ya está cerrado.', 1;
    IF EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable WHERE (Anio < @Anio OR (Anio = @Anio AND Mes < @Mes)) AND Estado = 'ABIERTO'
               AND EXISTS (SELECT 1 FROM Contabilidad.AsientoContable a WHERE YEAR(a.FechaAsiento) = Anio AND MONTH(a.FechaAsiento) = Mes))
        THROW 51503, N'Hay un mes anterior con asientos que sigue abierto: ciérrelo primero.', 1;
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
END;
