CREATE   FUNCTION Transacciones.fn_CalcularComision
        (@CodigoTipo varchar(30), @IdCanal int, @Monto decimal(18,2), @Fecha date)
    RETURNS TABLE AS RETURN
        SELECT c.IdComision, c.CodigoComision,
               CAST(CASE WHEN c.TipoCalculo = 'Fijo' THEN v.Valor
                         WHEN @Monto * v.Valor / 100 < c.MontoMinimo THEN c.MontoMinimo
                         WHEN @Monto * v.Valor / 100 > c.MontoMaximo THEN c.MontoMaximo
                         ELSE ROUND(@Monto * v.Valor / 100, 2) END AS decimal(18,2)) AS MontoComision
        FROM Transacciones.ComisionTipoTransaccion AS p
        JOIN Transacciones.Comisiones AS c ON c.IdComision = p.IdComision
        JOIN Transacciones.ComisionValor AS v ON v.IdComision = c.IdComision
        WHERE p.CodigoTipoTransaccion = @CodigoTipo AND p.IdCanal = @IdCanal
          AND p.Estado = 'A' AND c.Estado = 'A'
          AND p.VigenciaDesde <= @Fecha AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta > @Fecha)
          AND v.VigenciaDesde <= @Fecha AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta > @Fecha);
