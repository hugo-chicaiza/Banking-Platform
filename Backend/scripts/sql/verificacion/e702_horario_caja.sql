/* CooperativaDB · solo lectura. Antes y después de 202612081700_e702_horario_caja. */
SELECT CASE COUNT(*) WHEN 0 THEN 'SIN APLICAR' WHEN 10 THEN 'OK' ELSE 'REVISAR' END AS Migracion
FROM Parametros.Parametro
WHERE Estado = 'A' AND EsSensible = 1 AND AdmiteAgencia = 1
  AND (Clave LIKE 'CAJ[_]HORARIO[_]%' OR Clave = 'FUNCION_CAJA_HORARIO');

-- Recién aplicada: FUNCION_CAJA_HORARIO en 'false' y los demás sin valor.
SELECT p.Clave, v.IdAgencia, v.Valor, v.VigenciaDesde, v.VigenciaHasta
FROM Parametros.Parametro p
LEFT JOIN Parametros.ParametroValor v ON v.IdParametro = p.IdParametro AND v.Estado = 'A'
WHERE p.Clave LIKE 'CAJ[_]HORARIO[_]%' OR p.Clave = 'FUNCION_CAJA_HORARIO'
ORDER BY p.Clave, v.IdAgencia, v.VigenciaDesde;

-- Último día del calendario institucional: después no se puede abrir caja.
SELECT MAX(Fecha) AS UltimaFechaCalendario FROM Contabilidad.FechaContable;
