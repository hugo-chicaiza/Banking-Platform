/* E7-03 · Configuración institucional del DEPÓSITO en ventanilla (CooperativaDB).

   NO es una migración y NO se ejecuta automáticamente. Lo ejecuta en SSMS quien tenga la
   decisión institucional, después de revisar verificacion/e703_bloqueos_ventanilla.sql.
   Solo toca el depósito: no cambia FUNCION_CAJA_RETIRO ni exige el código de procesamiento
   de Cobro_Comision por SIS (ver configurar_azure_e705_cobro_sis.sql).

   - CAJ_MONTO_ORIGEN_FONDOS: obligatorio y GLOBAL (el parámetro no admite agencia).
   - FUNCION_CAJA_DEPOSITO: global o solo una agencia piloto. Obligatorio mientras la
     bandera no sea sensible. Con D10 (migración 202612121400) es sensible: se deja
     @HabilitarDeposito = NULL y se habilita por la API de parámetros, con la solicitud
     de un ADMIN y la aprobación de otra persona (PAR-EDITAR).
   - Ninguna clave sensible se escribe aquí (57807): eludiría la aprobación independiente.
   - CAJ_SERIES_DENOMINACIONES: opcional y GLOBAL. Lista JSON de billetes activos del
     catálogo, p. ej. N'["100.00"]'. Requiere la migración 202612091800. Para activar la
     política, verificar que el backend y frontend de E9-09 admitan las series al confirmar
     el cobro en efectivo. La activación exige @ConfirmarImpactoE909.

   Cada valor sigue la regla de E0-09: cierra el vigente anterior el día previo, enlaza el
   nuevo con IdValorAnterior y se niega si ya hay un valor programado desde esa fecha o
   después. Un valor vigente igual no se duplica. Sin decisiones completas no cambia nada. */
SET XACT_ABORT ON;
SET NOCOUNT ON;

/* ======================= DECISIONES (completar) ======================= */
DECLARE @Confirmar bit = 0;                         -- 1 para ejecutar
DECLARE @Responsable varchar(64) = NULL;            -- sujeto WorkOS de quien autorizó (user_...), queda en CreadoPor
DECLARE @VigenciaDesde date = NULL;                 -- desde cuándo rigen los valores
DECLARE @MontoOrigenFondos decimal(18,2) = NULL;    -- cumplimiento: USD; se exige con monto >= umbral
DECLARE @HabilitarDeposito bit = NULL;              -- FUNCION_CAJA_DEPOSITO
DECLARE @AgenciaDeposito char(3) = NULL;            -- NULL = global; o agencia piloto (solo la bandera)
DECLARE @SeriesDenominaciones nvarchar(500) = NULL; -- opcional, global: N'["100.00"]'; N'[]' = ninguno
DECLARE @ConfirmarImpactoE909 bit = 0;              -- 1 si se configuran series (ver encabezado)
/* ====================================================================== */

IF @Confirmar <> 1
    THROW 57790, 'Revise las decisiones y fije @Confirmar = 1.', 1;
IF DB_NAME() <> N'CooperativaDB'
    THROW 57791, 'Este script es para CooperativaDB.', 1;
IF @Responsable IS NULL OR @VigenciaDesde IS NULL OR @MontoOrigenFondos IS NULL
   OR (@HabilitarDeposito IS NULL AND (@AgenciaDeposito IS NOT NULL OR EXISTS (
        SELECT 1 FROM Parametros.Parametro WHERE Clave = 'FUNCION_CAJA_DEPOSITO' AND EsSensible = 0)))
    THROW 57792, 'Falta una decisión institucional: no se asumen valores por defecto.', 1;
IF @HabilitarDeposito IS NOT NULL AND EXISTS (
    SELECT 1 FROM Parametros.Parametro WHERE Clave = 'FUNCION_CAJA_DEPOSITO' AND EsSensible = 1)
    THROW 57807, 'FUNCION_CAJA_DEPOSITO es sensible (D10): deje @HabilitarDeposito = NULL y cámbiela por la API de parámetros con aprobación independiente.', 1;
IF @Responsable NOT LIKE 'user[_]%' OR LEN(@Responsable) <= 5
    THROW 57806, '@Responsable debe ser el sujeto WorkOS (user_...), como exige CK_ParametroValor_Actor.', 1;
IF @MontoOrigenFondos <= 0
    THROW 57793, 'El monto de origen de fondos debe ser positivo.', 1;
IF @AgenciaDeposito IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM Organizacion.Agencia WHERE IdAgencia = @AgenciaDeposito AND Estado = 'A')
    THROW 57795, 'La agencia no existe o no está activa.', 1;

-- Precondiciones del depósito: migraciones E7 y catálogo de la operación.
IF OBJECT_ID(N'Transacciones.TransaccionPersona', N'U') IS NULL
   OR COL_LENGTH(N'Transacciones.TipoTransaccionCanal', N'PrefijoComprobante') IS NULL
   OR COL_LENGTH(N'Transacciones.Transaccion', N'ClaveIdempotencia') IS NULL
    THROW 57796, 'Faltan migraciones E7 (ver docs/E7-inventario-migraciones.md).', 1;
IF NOT EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'CAJ_MONTO_ORIGEN_FONDOS' AND Estado = 'A')
   OR NOT EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'FUNCION_CAJA_DEPOSITO' AND Estado = 'A')
    THROW 57797, 'Faltan las definiciones de parámetros (202612021200, 202612021300).', 1;
IF @AgenciaDeposito IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM Parametros.Parametro WHERE Clave = 'FUNCION_CAJA_DEPOSITO' AND AdmiteAgencia = 1)
    THROW 57800, 'FUNCION_CAJA_DEPOSITO no admite alcance por agencia.', 1;
IF NOT EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccionCanal t
    JOIN Canal.Canal c ON c.IdCanal = t.IdCanal AND c.CodigoCanal = 'VENT' AND c.Estado = 'A'
    WHERE t.CodigoTipo = 'Deposito' AND t.Permitido = 1
      AND t.CodigoProcesamiento COLLATE Latin1_General_100_BIN2 NOT LIKE '%[^0-9]%'
      AND LEN(t.CodigoProcesamiento) = 6)
    THROW 57801, 'El depósito no está permitido en VENT o no tiene código de procesamiento.', 1;

-- Dependencia real con E7-05: solo si hay comisiones vigentes para el depósito en VENT,
-- su cobro se debita por SIS y necesita Cobro_Comision configurado en ese canal.
IF EXISTS (
    SELECT 1
    FROM Transacciones.Comisiones k
    JOIN Transacciones.ComisionValor v ON v.IdComision = k.IdComision
    JOIN Canal.Canal c ON c.IdCanal = k.IdCanal AND c.CodigoCanal = 'VENT'
    JOIN Transacciones.ComisionTipoTransaccion a
      ON a.IdComision = k.IdComision AND a.IdCanal = k.IdCanal
     AND a.CodigoTipoTransaccion = 'Deposito' AND a.Estado = 'A'
     AND a.VigenciaDesde <= @VigenciaDesde
     AND (a.VigenciaHasta IS NULL OR a.VigenciaHasta > @VigenciaDesde)
    WHERE k.Estado = 'A' AND v.VigenciaDesde <= @VigenciaDesde
      AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta > @VigenciaDesde))
   AND NOT EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccionCanal t
    JOIN Canal.Canal c ON c.IdCanal = t.IdCanal AND c.CodigoCanal = 'SIS' AND c.Estado = 'A'
    WHERE t.CodigoTipo = 'Cobro_Comision' AND t.Permitido = 1)
    THROW 57802, 'Hay comisiones vigentes para el depósito en VENT: configure antes el cobro por SIS (configurar_azure_e705_cobro_sis.sql).', 1;

IF @SeriesDenominaciones IS NOT NULL
BEGIN
    IF CHARINDEX(N'CAJ10_SERIES_PARAMETRIZADAS',
                 OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes'))) = 0
        THROW 57803, 'Aplique antes la migración 202612091800_caj10_series_parametrizadas.', 1;
    IF NOT EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'CAJ_SERIES_DENOMINACIONES' AND Estado = 'A')
        THROW 57797, 'Falta la definición de CAJ_SERIES_DENOMINACIONES (202612021300).', 1;
    -- Mismo contrato que E0-09 y el procedimiento: lista JSON de textos, valores faciales
    -- positivos de hasta dos decimales, sin repetir, cada uno un billete activo.
    IF ISJSON(@SeriesDenominaciones) = 0 OR LEFT(LTRIM(@SeriesDenominaciones), 1) <> N'['
       OR EXISTS (
            SELECT 1 FROM OPENJSON(@SeriesDenominaciones) e
            WHERE e.type <> 1
               OR e.value COLLATE Latin1_General_100_BIN2 LIKE '0[0-9]%'
               OR e.value COLLATE Latin1_General_100_BIN2 LIKE '%[^0-9.]%'
               OR TRY_CONVERT(decimal(10,2), e.value) IS NULL
               OR TRY_CONVERT(decimal(10,2), e.value) <> TRY_CONVERT(decimal(18,6), e.value)
               OR NOT EXISTS (SELECT 1 FROM Catalogo.Denominacion d
                              WHERE d.TipoPieza = 'Billete' AND d.Estado = 'A'
                                AND d.Valor = TRY_CONVERT(decimal(10,2), e.value)))
       OR EXISTS (SELECT TRY_CONVERT(decimal(10,2), value) FROM OPENJSON(@SeriesDenominaciones)
                  GROUP BY TRY_CONVERT(decimal(10,2), value) HAVING COUNT(*) > 1)
        THROW 57789, 'CAJ_SERIES_DENOMINACIONES debe listar billetes activos del catálogo, sin repetir.', 1;
    IF EXISTS (SELECT 1 FROM OPENJSON(@SeriesDenominaciones)) AND @ConfirmarImpactoE909 <> 1
        THROW 57804, 'Las series afectan el cobro en efectivo de E9-09: confirme con @ConfirmarImpactoE909 = 1.', 1;
END;

-- Intercalación explícita (error 468): Parametros.Parametro.Clave es Latin1_General_100_BIN2
-- en la migración de estructura y puede diferir del predeterminado de la base, que es el que
-- toman las columnas sin COLLATE de esta tabla variable. Cada comparación con p.Clave fija BIN2.
DECLARE @valores TABLE (
    Clave varchar(60) COLLATE Latin1_General_100_BIN2 NOT NULL,
    IdAgencia char(3) COLLATE DATABASE_DEFAULT NULL,
    Valor nvarchar(500) COLLATE DATABASE_DEFAULT NOT NULL);
INSERT @valores VALUES
    ('CAJ_MONTO_ORIGEN_FONDOS', NULL, CONVERT(nvarchar(500), @MontoOrigenFondos));
IF @HabilitarDeposito IS NOT NULL
    INSERT @valores VALUES ('FUNCION_CAJA_DEPOSITO', @AgenciaDeposito,
        CASE WHEN @HabilitarDeposito = 1 THEN N'true' ELSE N'false' END);
IF @SeriesDenominaciones IS NOT NULL
    INSERT @valores VALUES ('CAJ_SERIES_DENOMINACIONES', NULL, @SeriesDenominaciones);

BEGIN TRANSACTION;

-- Ninguna clave sensible (E0-08): bajo bloqueo, por si D10 se aplicó mientras tanto.
IF EXISTS (
    SELECT 1 FROM Parametros.Parametro p WITH (UPDLOCK, HOLDLOCK)
    JOIN @valores d ON d.Clave COLLATE Latin1_General_100_BIN2 = p.Clave
    WHERE p.EsSensible = 1)
    THROW 57807, 'Hay una clave sensible entre los valores: se cambia por la API de parámetros con aprobación independiente.', 1;

-- Valores programados desde la fecha o después: E0-09 exige cancelarlos antes.
IF EXISTS (
    SELECT 1 FROM Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
    JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
    JOIN @valores d ON d.Clave COLLATE Latin1_General_100_BIN2 = p.Clave
     AND (v.IdAgencia = d.IdAgencia OR (v.IdAgencia IS NULL AND d.IdAgencia IS NULL))
    WHERE v.Estado = 'A' AND v.VigenciaDesde >= @VigenciaDesde AND v.Valor <> d.Valor)
    THROW 57805, 'Hay un valor programado desde esa fecha o después: cancélelo en E0-09 antes.', 1;

DECLARE @cambios TABLE (
    Clave varchar(60) COLLATE Latin1_General_100_BIN2 NOT NULL, IdParametro int NOT NULL,
    IdAgencia char(3) COLLATE DATABASE_DEFAULT NULL, Valor nvarchar(500) COLLATE DATABASE_DEFAULT NOT NULL, IdAnterior int NULL, HastaAnterior date NULL);
INSERT @cambios (Clave, IdParametro, IdAgencia, Valor, IdAnterior, HastaAnterior)
SELECT d.Clave, p.IdParametro, d.IdAgencia, d.Valor, a.IdParametroValor, a.VigenciaHasta
FROM @valores d
JOIN Parametros.Parametro p ON p.Clave = d.Clave COLLATE Latin1_General_100_BIN2
OUTER APPLY (
    SELECT TOP (1) v.IdParametroValor, v.VigenciaHasta, v.Valor
    FROM Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
    WHERE v.IdParametro = p.IdParametro AND v.Estado = 'A'
      AND (v.IdAgencia = d.IdAgencia OR (v.IdAgencia IS NULL AND d.IdAgencia IS NULL))
      AND v.VigenciaDesde < @VigenciaDesde
      AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @VigenciaDesde)
    ORDER BY v.VigenciaDesde DESC) a
WHERE a.IdParametroValor IS NULL OR a.Valor <> d.Valor;   -- igual y vigente: sin cambios

UPDATE v SET VigenciaHasta = DATEADD(day, -1, @VigenciaDesde)
FROM Parametros.ParametroValor v
JOIN @cambios c ON c.IdAnterior = v.IdParametroValor;

INSERT Parametros.ParametroValor
    (IdParametro, IdAgencia, Valor, VigenciaDesde, CreadoPor, IdValorAnterior, VigenciaHastaAnterior)
SELECT c.IdParametro, c.IdAgencia, c.Valor, @VigenciaDesde, @Responsable, c.IdAnterior, c.HastaAnterior
FROM @cambios c
WHERE NOT EXISTS (   -- reejecución con la misma fecha: ya registrado
    SELECT 1 FROM Parametros.ParametroValor v
    WHERE v.IdParametro = c.IdParametro AND v.Estado = 'A' AND v.VigenciaDesde = @VigenciaDesde
      AND (v.IdAgencia = c.IdAgencia OR (v.IdAgencia IS NULL AND c.IdAgencia IS NULL)));

COMMIT;

-- Resultado: valores vigentes desde la fecha decidida.
SELECT p.Clave, v.IdAgencia, v.Valor, v.VigenciaDesde, v.VigenciaHasta, v.CreadoPor
FROM Parametros.ParametroValor v
JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
JOIN @valores d ON d.Clave COLLATE Latin1_General_100_BIN2 = p.Clave
 AND (v.IdAgencia = d.IdAgencia OR (v.IdAgencia IS NULL AND d.IdAgencia IS NULL))
WHERE v.Estado = 'A' AND v.VigenciaDesde <= @VigenciaDesde
  AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @VigenciaDesde);

-- Lo que el backend resuelve del catálogo (canal VENT, fila Deposito y país de cada agencia)
-- se comprueba con la sección 10 de verificacion/e703_bloqueos_ventanilla.sql (solo lectura).
