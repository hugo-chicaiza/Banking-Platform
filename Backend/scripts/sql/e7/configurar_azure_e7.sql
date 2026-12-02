/* E7-01 / E7-03 / E7-04 · Configuración institucional de la ventanilla en CooperativaDB.

   NO es una migración y NO se ejecuta automáticamente. Lo ejecuta, una vez aplicadas las
   migraciones E7, quien tenga la decisión institucional de cada valor. Cada valor es una
   variable obligatoria: si queda en NULL el script se detiene sin cambiar nada. No hay
   códigos de procesamiento ni montos por defecto.

   Preferir E0-09 (Parámetros, con aprobación) para las banderas y el umbral: este script es
   la alternativa documentada cuando E0-09 aún no administra estas claves en el ambiente.
   Idempotente: un valor vigente igual no se duplica; uno distinto se cierra y se reemplaza. */
SET XACT_ABORT ON;
SET NOCOUNT ON;

/* ======================= DECISIONES (completar) ======================= */
DECLARE @Confirmar bit = 0;                      -- 1 para ejecutar
DECLARE @Responsable varchar(64) = NULL;         -- quién autorizó (queda en CreadoPor)
DECLARE @VigenciaDesde date = NULL;              -- fecha de vigencia de los valores
DECLARE @MontoOrigenFondos decimal(18,2) = NULL; -- cumplimiento: CAJ_MONTO_ORIGEN_FONDOS (USD)
DECLARE @CodigoProcesamientoCobro char(6) = NULL;-- institucional para Cobro_Comision por SIS
DECLARE @HabilitarDeposito bit = NULL;           -- FUNCION_CAJA_DEPOSITO
DECLARE @HabilitarRetiro bit = NULL;             -- FUNCION_CAJA_RETIRO
DECLARE @Agencia char(3) = NULL;                 -- NULL = global; o agencia piloto
DECLARE @SeriesDenominaciones nvarchar(500) = NULL; -- opcional, JSON: N'["100.00","50.00"]'
/* ====================================================================== */

IF @Confirmar <> 1
    THROW 57790, 'Revise las decisiones y fije @Confirmar = 1.', 1;
IF DB_NAME() <> N'CooperativaDB'
    THROW 57791, 'Este script es para CooperativaDB.', 1;
IF @Responsable IS NULL OR @VigenciaDesde IS NULL OR @MontoOrigenFondos IS NULL
   OR @CodigoProcesamientoCobro IS NULL OR @HabilitarDeposito IS NULL OR @HabilitarRetiro IS NULL
    THROW 57792, 'Falta una decisión institucional: no se asumen valores por defecto.', 1;
IF @MontoOrigenFondos <= 0
    THROW 57793, 'El monto de origen de fondos debe ser positivo.', 1;
IF @CodigoProcesamientoCobro COLLATE Latin1_General_100_BIN2 LIKE '%[^0-9]%'
   OR LEN(@CodigoProcesamientoCobro) <> 6
    THROW 57794, 'El código de procesamiento debe tener seis dígitos.', 1;
IF @SeriesDenominaciones IS NOT NULL AND (ISJSON(@SeriesDenominaciones) = 0
   OR LEFT(LTRIM(@SeriesDenominaciones), 1) <> N'[')
    THROW 57789, 'CAJ_SERIES_DENOMINACIONES debe ser una lista JSON de valores faciales.', 1;
IF @Agencia IS NOT NULL AND NOT EXISTS (SELECT 1 FROM Organizacion.Agencia WHERE IdAgencia = @Agencia)
    THROW 57795, 'La agencia no existe.', 1;

-- Precondiciones: migraciones E7 aplicadas y catálogos institucionales presentes.
IF OBJECT_ID(N'Transacciones.TransaccionPersona', N'U') IS NULL
   OR COL_LENGTH(N'Transacciones.TipoTransaccionCanal', N'PrefijoComprobante') IS NULL
   OR COL_LENGTH(N'Transacciones.Transaccion', N'ClaveIdempotencia') IS NULL
    THROW 57796, 'Faltan migraciones E7 (ver docs/E7-01-03-04-ventanilla.md).', 1;
IF NOT EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'CAJ_MONTO_ORIGEN_FONDOS')
   OR NOT EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'FUNCION_CAJA_DEPOSITO')
   OR NOT EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'FUNCION_CAJA_RETIRO')
    THROW 57797, 'Faltan las definiciones de parámetros (202612021200, 202612021300).', 1;
IF NOT EXISTS (SELECT 1 FROM Canal.Canal WHERE CodigoCanal = 'SIS' AND Estado = 'A')
   OR NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion
                  WHERE CodigoTipo = 'Cobro_Comision' AND Estado = 'A' AND Naturaleza = 'D')
   OR NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WHERE Codigo = 'CUENTAS_COMISION')
    THROW 57798, 'Falta el canal SIS, el tipo Cobro_Comision o el asiento CUENTAS_COMISION.', 1;

BEGIN TRANSACTION;

-- 1. Parámetros E0-09: cierra el valor vigente distinto y registra el decidido.
DECLARE @valores TABLE (Clave varchar(60) PRIMARY KEY, Valor nvarchar(500) NOT NULL);
INSERT @valores VALUES
    ('CAJ_MONTO_ORIGEN_FONDOS', CONVERT(nvarchar(500), @MontoOrigenFondos)),
    ('FUNCION_CAJA_DEPOSITO', CASE WHEN @HabilitarDeposito = 1 THEN N'true' ELSE N'false' END),
    ('FUNCION_CAJA_RETIRO', CASE WHEN @HabilitarRetiro = 1 THEN N'true' ELSE N'false' END);
IF @SeriesDenominaciones IS NOT NULL
    INSERT @valores VALUES ('CAJ_SERIES_DENOMINACIONES', @SeriesDenominaciones);

UPDATE v SET VigenciaHasta = DATEADD(day, -1, @VigenciaDesde)
FROM Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
JOIN @valores d ON d.Clave = p.Clave
WHERE v.Estado = 'A' AND v.Valor <> d.Valor
  AND (v.IdAgencia = @Agencia OR (v.IdAgencia IS NULL AND @Agencia IS NULL))
  AND v.VigenciaDesde < @VigenciaDesde
  AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @VigenciaDesde);

INSERT Parametros.ParametroValor (IdParametro, IdAgencia, Valor, VigenciaDesde, CreadoPor)
SELECT p.IdParametro, @Agencia, d.Valor, @VigenciaDesde, @Responsable
FROM @valores d
JOIN Parametros.Parametro p ON p.Clave = d.Clave
WHERE NOT EXISTS (
    SELECT 1 FROM Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
    WHERE v.IdParametro = p.IdParametro AND v.Estado = 'A' AND v.Valor = d.Valor
      AND (v.IdAgencia = @Agencia OR (v.IdAgencia IS NULL AND @Agencia IS NULL))
      AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @VigenciaDesde)
);

-- 2. Cobro de comisiones por el canal interno SIS (E7-05), con el código institucional.
INSERT Transacciones.TipoTransaccionCanal
    (CodigoTipo, IdCanal, Permitido, CodigoProcesamiento, CodigoTipoAsiento, CodigoMovimientoCaja)
SELECT 'Cobro_Comision', c.IdCanal, 1, @CodigoProcesamientoCobro, 'CUENTAS_COMISION', NULL
FROM Canal.Canal c
WHERE c.CodigoCanal = 'SIS'
  AND NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal t WITH (UPDLOCK, HOLDLOCK)
                  WHERE t.CodigoTipo = 'Cobro_Comision' AND t.IdCanal = c.IdCanal);
IF EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal t
           JOIN Canal.Canal c ON c.IdCanal = t.IdCanal AND c.CodigoCanal = 'SIS'
           WHERE t.CodigoTipo = 'Cobro_Comision' AND t.CodigoProcesamiento <> @CodigoProcesamientoCobro)
    THROW 57799, 'El cobro por SIS ya tiene otro código de procesamiento: revise antes de cambiarlo.', 1;

COMMIT;

-- 3. Valores para el App Service (no son secretos): los Id se leen, no se suponen.
SELECT 'CAJA_DEPOSITO_CANAL / CAJA_RETIRO_CANAL' AS Variable, CONVERT(varchar(20), IdCanal) AS Valor
FROM Canal.Canal WHERE CodigoCanal = 'VENT'
UNION ALL
SELECT 'CAJA_DEPOSITO_PROCESAMIENTO', CodigoProcesamiento
FROM Transacciones.TipoTransaccionCanal t JOIN Canal.Canal c ON c.IdCanal = t.IdCanal
WHERE c.CodigoCanal = 'VENT' AND t.CodigoTipo = 'Deposito'
UNION ALL
SELECT 'CAJA_RETIRO_PROCESAMIENTO', CodigoProcesamiento
FROM Transacciones.TipoTransaccionCanal t JOIN Canal.Canal c ON c.IdCanal = t.IdCanal
WHERE c.CodigoCanal = 'VENT' AND t.CodigoTipo = 'Retiro';
