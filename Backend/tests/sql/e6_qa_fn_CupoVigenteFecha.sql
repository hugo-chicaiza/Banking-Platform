CREATE   FUNCTION Canal.fn_CupoVigenteFecha(@IdCuenta int,@IdCanal int,@Fecha date)
    RETURNS TABLE AS RETURN
    SELECT CASE WHEN cc.IdCanalCupo IS NULL THEN 'SUBPRODUCTO' ELSE 'CUENTA' END AS Origen,
      CASE WHEN cc.CupoDiario<p.CupoDiarioMaximo THEN cc.CupoDiario ELSE p.CupoDiarioMaximo END AS CupoDiario,
      CASE WHEN cc.CupoMensual<p.CupoMensualMaximo THEN cc.CupoMensual ELSE p.CupoMensualMaximo END AS CupoMensual,
      CASE WHEN cc.MontoMaxTransaccion<p.MontoMaxTransaccion THEN cc.MontoMaxTransaccion ELSE p.MontoMaxTransaccion END AS MontoMaxTransaccion,
      CASE WHEN cc.MaxTransaccionesDia<p.MaxTransaccionesDia THEN cc.MaxTransaccionesDia ELSE p.MaxTransaccionesDia END AS MaxTransaccionesDia
    FROM Cuentas.Cuenta cuenta
    JOIN Canal.Canal ca ON ca.IdCanal=@IdCanal AND ca.Estado='A'
    CROSS APPLY(SELECT TOP(1) x.* FROM ProductosFinancieros.ProductoCanalCupo x
      WHERE x.IdSubProducto=cuenta.IdSubProducto AND x.IdCanal=@IdCanal AND x.EstadoCupo='A'
        AND x.VigenciaDesde<=@Fecha
        AND (x.VigenciaHasta IS NULL OR x.VigenciaHasta>=@Fecha)
      ORDER BY x.VigenciaDesde DESC,x.IdProductoCanalCupo DESC) p
    LEFT JOIN Canal.CanalCupoClienteCustom cc ON cc.IdCuenta=cuenta.IdCuenta AND cc.IdCanal=@IdCanal
      AND cc.Estado='A' AND (cc.FechaVigencia IS NULL OR cc.FechaVigencia>=@Fecha)
    WHERE cuenta.IdCuenta=@IdCuenta
