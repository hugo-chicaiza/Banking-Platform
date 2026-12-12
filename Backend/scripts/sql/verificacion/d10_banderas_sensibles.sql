/* D10 · CooperativaDB · solo lectura. Antes y después de las migraciones 202612121400 y
   202612121410. No escribe nada; se ejecuta en SSMS sobre CooperativaDB.

   1. Las seis banderas de ventanilla: LISTO cuando son sensibles (EsSensible=1).
      Antes de D10, REVISAR es lo esperado; FUNCION_CAJA_TRANSFERENCIA aparece como
      FALTA hasta aplicar 202612121410.
   2. Valores programados a futuro en esas banderas, con su compatibilidad: INCOMPATIBLE
      (detiene 202612121400 con 57231: entraría en vigor sin aprobación), SIN_APROBACION
      (registrado sin solicitud: revisar) o APROBADO. Antes de 202612121400 debe estar vacío.
   3. Claves que D10 no toca (HORARIO, IMPUESTO, ATM, PARAMETRO_APROBACION): sus
      propiedades deben ser idénticas antes y después.
   4. Valor vigente hoy de cada bandera, global y por agencia.
   5. Filas VENT de las operaciones con bandera y su Permitido.
   6. Conservación del historial de las seis banderas: filas por estado, rango de Id y
      huella. D1 no cambia ninguna; D2 solo añade su valor inicial. Comparar antes y
      después de cada migración y de cada reversión: debe coincidir. */
SET NOCOUNT ON;
DECLARE @Hoy date = CONVERT(date, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');

-- 1
SELECT b.Clave,
       p.EsSensible, p.AdmiteAgencia, p.Estado, p.TipoDato,
       CASE WHEN p.IdParametro IS NULL THEN 'FALTA'
            WHEN p.EsSensible = 1 AND p.Estado = 'A' AND p.TipoDato = 'Booleano' THEN 'LISTO'
            ELSE 'REVISAR' END AS Estado_D10
FROM (VALUES ('FUNCION_CAJA_APORTE'), ('FUNCION_CAJA_DEPOSITO'),
             ('FUNCION_CAJA_PAGO_REDENCION'), ('FUNCION_CAJA_RETIRO'),
             ('FUNCION_TRANSACCION_REVERSO'), ('FUNCION_CAJA_TRANSFERENCIA')) b (Clave)
LEFT JOIN Parametros.Parametro p ON p.Clave = b.Clave
ORDER BY b.Clave;

-- 2
SELECT p.Clave, v.IdParametroValor, v.IdAgencia, v.Valor, v.VigenciaDesde, v.CreadoPor,
       v.IdSolicitud,
       CASE WHEN p.EsSensible = 0 THEN 'INCOMPATIBLE'
            WHEN v.IdSolicitud IS NULL THEN 'SIN_APROBACION'
            ELSE 'APROBADO' END AS Compatibilidad
FROM Parametros.ParametroValor v
JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_PAGO_REDENCION',
                  'FUNCION_CAJA_RETIRO', 'FUNCION_TRANSACCION_REVERSO', 'FUNCION_CAJA_TRANSFERENCIA')
  AND v.Estado = 'A' AND v.VigenciaDesde > @Hoy
ORDER BY p.Clave, v.VigenciaDesde;

-- 3
SELECT p.Clave, p.EsSensible, p.AdmiteAgencia, p.Estado, p.TipoDato, p.Modulo
FROM Parametros.Parametro p
WHERE p.Clave IN ('FUNCION_CAJA_HORARIO', 'FUNCION_COMISION_IMPUESTO',
                  'FUNCION_PARAMETRO_APROBACION')
   OR p.Clave LIKE 'FUNCION[_]ATM[_]%'
ORDER BY p.Clave;

-- 4
SELECT p.Clave, COALESCE(CONVERT(varchar(8), v.IdAgencia), '(global)') AS Alcance, v.Valor, v.VigenciaDesde,
       v.VigenciaHasta, v.CreadoPor, v.IdSolicitud
FROM Parametros.Parametro p
JOIN Parametros.ParametroValor v ON v.IdParametro = p.IdParametro
WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_PAGO_REDENCION',
                  'FUNCION_CAJA_RETIRO', 'FUNCION_TRANSACCION_REVERSO', 'FUNCION_CAJA_TRANSFERENCIA')
  AND v.Estado = 'A' AND v.VigenciaDesde <= @Hoy
  AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @Hoy)
ORDER BY p.Clave, v.IdAgencia;

-- 5
SELECT t.CodigoTipo, t.Permitido, t.CodigoProcesamiento, t.PrefijoComprobante
FROM Transacciones.TipoTransaccionCanal t
JOIN Canal.Canal c ON c.IdCanal = t.IdCanal AND c.CodigoCanal = 'VENT'
WHERE t.CodigoTipo IN ('Deposito', 'Retiro', 'Aporte_Certificado', 'Redencion_Certificado',
                       'Transferencia_Enviada', 'Transferencia_Recibida')
ORDER BY t.CodigoTipo;

-- 6
SELECT p.Clave, COUNT(v.IdParametroValor) AS Filas,
       SUM(CASE WHEN v.Estado = 'A' THEN 1 ELSE 0 END) AS Activas,
       SUM(CASE WHEN v.Estado = 'C' THEN 1 ELSE 0 END) AS Canceladas,
       MIN(v.IdParametroValor) AS PrimerId, MAX(v.IdParametroValor) AS UltimoId,
       CHECKSUM_AGG(BINARY_CHECKSUM(v.IdParametroValor, v.IdAgencia, v.Valor, v.VigenciaDesde,
                                    v.VigenciaHasta, v.Estado, v.IdSolicitud, v.CreadoPor,
                                    v.IdValorAnterior, v.VigenciaHastaAnterior)) AS Huella
FROM Parametros.Parametro p
LEFT JOIN Parametros.ParametroValor v ON v.IdParametro = p.IdParametro
WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_PAGO_REDENCION',
                  'FUNCION_CAJA_RETIRO', 'FUNCION_TRANSACCION_REVERSO', 'FUNCION_CAJA_TRANSFERENCIA')
GROUP BY p.Clave
ORDER BY p.Clave;
