/* Solo fuera de producción. Borra las banderas solo si conservan el valor inicial apagado. */
SET XACT_ABORT ON;
BEGIN TRANSACTION;
DELETE v FROM Parametros.ParametroValor v
JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
WHERE p.Clave IN ('FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_RETIRO')
  AND v.Valor = 'false' AND v.CreadoPor IS NULL AND v.IdSolicitud IS NULL
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor o
                  WHERE o.IdParametro = p.IdParametro AND o.IdParametroValor <> v.IdParametroValor);
DELETE p FROM Parametros.Parametro p
WHERE p.Clave IN ('FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_RETIRO', 'CAJ_SERIES_DENOMINACIONES')
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WHERE v.IdParametro = p.IdParametro);
COMMIT;
