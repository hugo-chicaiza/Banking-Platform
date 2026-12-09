/* E7-02 · CooperativaDB · Solo lectura. Qué rige por agencia en @Fecha y qué falta para activar. */
DECLARE @Fecha date = CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE 'SA Pacific Standard Time');
-- SET @Fecha = '<AAAA-MM-DD>';
WITH Rige AS (
    SELECT a.IdAgencia, p.Clave, h.IdAgencia AS Alcance, h.Valor, h.VigenciaDesde, h.VigenciaHasta, h.IdSolicitud, h.IdParametroValor
    FROM Organizacion.Agencia a
    JOIN Parametros.Parametro p ON p.Clave LIKE 'CAJ[_]HORARIO[_]%' OR p.Clave = 'FUNCION_CAJA_HORARIO'
    OUTER APPLY (
        SELECT TOP (1) v.* FROM Parametros.ParametroValor v
        WHERE v.IdParametro = p.IdParametro AND v.Estado = 'A' AND v.VigenciaDesde <= @Fecha
          AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @Fecha) AND (v.IdAgencia = a.IdAgencia OR v.IdAgencia IS NULL)
        ORDER BY CASE WHEN v.IdAgencia IS NULL THEN 1 ELSE 0 END, v.VigenciaDesde DESC) h
    WHERE a.Estado = 'A')
SELECT IdAgencia, Clave, Valor, CASE WHEN IdParametroValor IS NULL THEN '-' WHEN Alcance IS NULL THEN 'Institucional' ELSE 'Agencia' END AS Origen,
    VigenciaDesde, VigenciaHasta,
    CASE WHEN Clave = 'FUNCION_CAJA_HORARIO' THEN CASE WHEN Valor = 'true' THEN 'ENCENDIDA' ELSE 'APAGADA' END
         WHEN IdParametroValor IS NULL THEN CASE WHEN Clave = 'CAJ_HORARIO_EXCEPCIONES' THEN 'SIN EXCEPCIONES' ELSE 'FALTA' END
         WHEN IdSolicitud IS NULL THEN 'SIN APROBACION' WHEN IdSolicitud < 0 THEN 'OK (acta)' ELSE 'OK (E0-08)' END AS Estado
FROM Rige ORDER BY IdAgencia, Clave;
