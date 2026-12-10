/* CAJ · Mínimo de apertura y máximo de efectivo por caja. SOLO LECTURA.

   Ejecutar en CooperativaDB con SSMS antes y después de 202612101000_caj_monto_minimo_apertura
   y antes de solicitar cualquier valor. Solo SELECT: no crea tablas, no cambia datos ni
   carga el mínimo. El mínimo (CAJ_MONTO_MINIMO_APERTURA) y el máximo de cada caja
   (LimiteEfectivoCaja) se cambian por la API con aprobación de otra persona (E1-10):
     - mínimo: POST /api/v1/parametros/CAJ_MONTO_MINIMO_APERTURA/valores
               {"valor": "5000.00", "vigenciaDesde": "AAAA-MM-DD", "idAgencia": null}
     - máximo: PUT  /api/v1/caja/cajas-fisicas/{idCajaFisica}/limite-efectivo
               {"limiteEfectivoCaja": "15000.00"}

   @MontoPropuesto ensaya un mínimo INSTITUCIONAL (la propuesta inicial es $5.000) desde
   @DesdePropuesto, respetando los valores propios de cada agencia. No se registra.

   Resultados:
    1. Definición del parámetro (existe tras la migración, nace sin valor).
    2. Valores activos con su vigencia (institucionales y por agencia).
    3. Mínimo efectivo hoy por agencia activa (el de la agencia prevalece).
    4. Cajas activas: máximo frente al mínimo efectivo de hoy.
    5. Ensayo de @MontoPropuesto: cajas que impedirían programarlo.
    6. Jornadas abiertas por caja (un cambio de máximo no las bloquea; ver documentación). */

SET NOCOUNT ON;
DECLARE @MontoPropuesto decimal(18,2) = 5000.00;   -- propuesta; ajustar para ensayar otro
DECLARE @Hoy date = CONVERT(date, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');
DECLARE @DesdePropuesto date = @Hoy;

-- 1. Definición ---------------------------------------------------------------------------
SELECT DB_NAME() AS Base, @Hoy AS FechaEcuador, p.IdParametro, p.Clave, p.TipoDato, p.Unidad,
       p.ValorMinimo, p.EsSensible, p.AdmiteAgencia, p.Estado,
       CASE WHEN p.IdParametro IS NULL THEN 'FALTA MIGRACION 202612101000'
            WHEN p.EsSensible = 1 AND p.AdmiteAgencia = 1 AND p.Estado = 'A' THEN 'LISTO'
            ELSE 'REVISAR' END AS Resultado
FROM (SELECT 1 AS x) d
LEFT JOIN Parametros.Parametro p ON p.Clave = 'CAJ_MONTO_MINIMO_APERTURA';

-- 2. Valores activos ------------------------------------------------------------------------
SELECT v.IdParametroValor, COALESCE(v.IdAgencia, 'INSTITUCIONAL') AS Alcance, v.Valor,
       v.VigenciaDesde, v.VigenciaHasta, v.CreadoPor, v.IdSolicitud,
       CASE WHEN v.VigenciaDesde > @Hoy THEN 'PROGRAMADO'
            WHEN v.VigenciaHasta < @Hoy THEN 'HISTORICO' ELSE 'VIGENTE' END AS Situacion
FROM Parametros.ParametroValor v
JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
WHERE p.Clave = 'CAJ_MONTO_MINIMO_APERTURA' AND v.Estado = 'A'
ORDER BY v.IdAgencia, v.VigenciaDesde;

-- 3 y 4. Mínimo efectivo de hoy por agencia y cajas activas --------------------------------
WITH Valores AS (
    SELECT v.IdAgencia, TRY_CONVERT(decimal(18,2), v.Valor) AS Monto, v.VigenciaDesde
    FROM Parametros.ParametroValor v
    JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
    WHERE p.Clave = 'CAJ_MONTO_MINIMO_APERTURA' AND v.Estado = 'A'
      AND v.VigenciaDesde <= @Hoy AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @Hoy)
), Minimos AS (
    SELECT a.IdAgencia, m.Monto AS MinimoHoy, m.Origen
    FROM Organizacion.Agencia a
    OUTER APPLY (
        SELECT TOP (1) x.Monto,
               CASE WHEN x.IdAgencia IS NULL THEN 'INSTITUCIONAL' ELSE 'AGENCIA' END AS Origen
        FROM Valores x
        WHERE x.IdAgencia = a.IdAgencia OR x.IdAgencia IS NULL
        ORDER BY CASE WHEN x.IdAgencia IS NULL THEN 1 ELSE 0 END, x.VigenciaDesde DESC) m
    WHERE a.Estado = 'A'
)
SELECT m.IdAgencia, m.MinimoHoy, m.Origen, c.IdCajaFisica, c.CodigoCaja, c.LimiteEfectivoCaja,
       CASE WHEN c.IdCajaFisica IS NULL THEN 'SIN CAJAS ACTIVAS'
            WHEN c.LimiteEfectivoCaja IS NULL THEN 'SIN MAXIMO'
            WHEN m.MinimoHoy IS NULL THEN 'SIN MINIMO'
            WHEN m.MinimoHoy > c.LimiteEfectivoCaja THEN 'CONFLICTO'
            ELSE 'COMPATIBLE' END AS Resultado
FROM Minimos m
LEFT JOIN Caja.CajaFisica c ON c.IdAgencia = m.IdAgencia AND c.Estado = 1
ORDER BY m.IdAgencia, c.CodigoCaja;

-- 5. Ensayo del mínimo institucional propuesto ---------------------------------------------
-- Una agencia con valor propio vigente en @DesdePropuesto conserva ese valor.
SELECT c.IdAgencia, c.IdCajaFisica, c.CodigoCaja, c.LimiteEfectivoCaja,
       @MontoPropuesto AS MinimoPropuesto, @DesdePropuesto AS Desde,
       CASE WHEN c.LimiteEfectivoCaja IS NULL THEN 'SIN MAXIMO: DEFINIR ANTES'
            WHEN c.LimiteEfectivoCaja < @MontoPropuesto THEN 'BLOQUEA: SUBIR EL MAXIMO'
            WHEN c.LimiteEfectivoCaja = @MontoPropuesto THEN 'JUSTO: INICIAL = MAXIMO'
            ELSE 'COMPATIBLE' END AS Resultado
FROM Caja.CajaFisica c
WHERE c.Estado = 1
  AND NOT EXISTS (
    SELECT 1 FROM Parametros.ParametroValor v
    JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
    WHERE p.Clave = 'CAJ_MONTO_MINIMO_APERTURA' AND v.Estado = 'A' AND v.IdAgencia = c.IdAgencia
      AND v.VigenciaDesde <= @DesdePropuesto
      AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @DesdePropuesto))
ORDER BY CASE WHEN c.LimiteEfectivoCaja >= @MontoPropuesto THEN 1 ELSE 0 END,
         c.IdAgencia, c.CodigoCaja;

-- 6. Jornadas abiertas por caja --------------------------------------------------------------
SELECT j.IdCajaFisica, c.CodigoCaja, c.IdAgencia, COUNT(*) AS JornadasAbiertas,
       MIN(j.FechaHoraApertura) AS DesdeApertura
FROM Caja.JornadasCaja j
JOIN Caja.CajaFisica c ON c.IdCajaFisica = j.IdCajaFisica
WHERE j.Estado = 'ABIERTA'
GROUP BY j.IdCajaFisica, c.CodigoCaja, c.IdAgencia
ORDER BY c.IdAgencia, c.CodigoCaja;
