/* E7-04 · Habilitación del RETIRO en ventanilla (CooperativaDB).

   NO es una migración y NO se ejecuta automáticamente. Solo cambia FUNCION_CAJA_RETIRO
   (global o una agencia piloto) con la regla de E0-09: cierra el valor vigente anterior el
   día previo, enlaza el nuevo con IdValorAnterior y se niega si ya hay un valor programado
   desde esa fecha o después. Si hay comisiones vigentes para el retiro en VENT, exige el
   cobro por SIS configurado (configurar_azure_e705_cobro_sis.sql). */
SET XACT_ABORT ON;
SET NOCOUNT ON;

/* ======================= DECISIONES (completar) ======================= */
DECLARE @Confirmar bit = 0;               -- 1 para ejecutar
DECLARE @Responsable varchar(64) = NULL;  -- sujeto WorkOS de quien autorizó (user_...), queda en CreadoPor
DECLARE @VigenciaDesde date = NULL;       -- desde cuándo rige
DECLARE @HabilitarRetiro bit = NULL;      -- FUNCION_CAJA_RETIRO
DECLARE @AgenciaRetiro char(3) = NULL;    -- NULL = global; o agencia piloto
/* ====================================================================== */

IF @Confirmar <> 1
    THROW 57790, 'Revise las decisiones y fije @Confirmar = 1.', 1;
IF DB_NAME() <> N'CooperativaDB'
    THROW 57791, 'Este script es para CooperativaDB.', 1;
IF @Responsable IS NULL OR @VigenciaDesde IS NULL OR @HabilitarRetiro IS NULL
    THROW 57792, 'Falta una decisión institucional: no se asumen valores por defecto.', 1;
IF @Responsable NOT LIKE 'user[_]%' OR LEN(@Responsable) <= 5
    THROW 57806, '@Responsable debe ser el sujeto WorkOS (user_...), como exige CK_ParametroValor_Actor.', 1;
IF @AgenciaRetiro IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM Organizacion.Agencia WHERE IdAgencia = @AgenciaRetiro AND Estado = 'A')
    THROW 57795, 'La agencia no existe o no está activa.', 1;
IF NOT EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'FUNCION_CAJA_RETIRO' AND Estado = 'A')
    THROW 57797, 'Falta la definición de FUNCION_CAJA_RETIRO (202612021300).', 1;
IF @AgenciaRetiro IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM Parametros.Parametro WHERE Clave = 'FUNCION_CAJA_RETIRO' AND AdmiteAgencia = 1)
    THROW 57800, 'FUNCION_CAJA_RETIRO no admite alcance por agencia.', 1;
IF NOT EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccionCanal t
    JOIN Canal.Canal c ON c.IdCanal = t.IdCanal AND c.CodigoCanal = 'VENT' AND c.Estado = 'A'
    WHERE t.CodigoTipo = 'Retiro' AND t.Permitido = 1
      AND t.CodigoProcesamiento COLLATE Latin1_General_100_BIN2 NOT LIKE '%[^0-9]%'
      AND LEN(t.CodigoProcesamiento) = 6)
    THROW 57801, 'El retiro no está permitido en VENT o no tiene código de procesamiento.', 1;
-- Comisiones del retiro en VENT vigentes en la fecha (asignación y valor) y cobro por SIS.
DECLARE @ComisionesRetiro int = (
    SELECT COUNT(*)
    FROM Transacciones.ComisionTipoTransaccion a
    JOIN Canal.Canal c ON c.IdCanal = a.IdCanal AND c.CodigoCanal = 'VENT'
    JOIN Transacciones.Comisiones k
      ON k.IdComision = a.IdComision AND k.IdCanal = a.IdCanal AND k.Estado = 'A'
    WHERE a.CodigoTipoTransaccion = 'Retiro' AND a.Estado = 'A'
      AND @VigenciaDesde >= a.VigenciaDesde AND @VigenciaDesde < ISNULL(a.VigenciaHasta, '99991231')
      AND EXISTS (SELECT 1 FROM Transacciones.ComisionValor v
                  WHERE v.IdComision = k.IdComision AND @VigenciaDesde >= v.VigenciaDesde
                    AND @VigenciaDesde < ISNULL(v.VigenciaHasta, '99991231')));
DECLARE @CobroSis int = (
    SELECT COUNT(*) FROM Canal.Canal c
    JOIN Transacciones.TipoTransaccionCanal t ON t.IdCanal = c.IdCanal
     AND t.CodigoTipo = 'Cobro_Comision' AND t.Permitido = 1
    WHERE c.CodigoCanal = 'SIS' AND c.Estado = 'A');
IF @HabilitarRetiro = 1 AND @ComisionesRetiro > 0 AND @CobroSis = 0
    THROW 57802, 'Hay comisiones vigentes para el retiro en VENT: configure antes el cobro por SIS (configurar_azure_e705_cobro_sis.sql).', 1;

DECLARE @IdParametro int = (SELECT IdParametro FROM Parametros.Parametro WHERE Clave = 'FUNCION_CAJA_RETIRO');
DECLARE @Valor nvarchar(500) = CASE WHEN @HabilitarRetiro = 1 THEN N'true' ELSE N'false' END;
DECLARE @IdAnterior int, @HastaAnterior date, @ValorAnterior nvarchar(500);

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Parametros.ParametroValor WITH (UPDLOCK, HOLDLOCK)
    WHERE IdParametro = @IdParametro AND Estado = 'A' AND VigenciaDesde >= @VigenciaDesde
      AND Valor <> @Valor
      AND (IdAgencia = @AgenciaRetiro OR (IdAgencia IS NULL AND @AgenciaRetiro IS NULL)))
    THROW 57805, 'Hay un valor programado desde esa fecha o después: cancélelo en E0-09 antes.', 1;

SELECT TOP (1) @IdAnterior = IdParametroValor, @HastaAnterior = VigenciaHasta, @ValorAnterior = Valor
FROM Parametros.ParametroValor WITH (UPDLOCK, HOLDLOCK)
WHERE IdParametro = @IdParametro AND Estado = 'A'
  AND (IdAgencia = @AgenciaRetiro OR (IdAgencia IS NULL AND @AgenciaRetiro IS NULL))
  AND VigenciaDesde < @VigenciaDesde
  AND (VigenciaHasta IS NULL OR VigenciaHasta >= @VigenciaDesde)
ORDER BY VigenciaDesde DESC;

IF (@IdAnterior IS NULL OR @ValorAnterior <> @Valor)
   AND NOT EXISTS (
    SELECT 1 FROM Parametros.ParametroValor
    WHERE IdParametro = @IdParametro AND Estado = 'A' AND VigenciaDesde = @VigenciaDesde
      AND (IdAgencia = @AgenciaRetiro OR (IdAgencia IS NULL AND @AgenciaRetiro IS NULL)))
BEGIN
    IF @IdAnterior IS NOT NULL
        UPDATE Parametros.ParametroValor SET VigenciaHasta = DATEADD(day, -1, @VigenciaDesde)
        WHERE IdParametroValor = @IdAnterior;
    INSERT Parametros.ParametroValor
        (IdParametro, IdAgencia, Valor, VigenciaDesde, CreadoPor, IdValorAnterior, VigenciaHastaAnterior)
    VALUES (@IdParametro, @AgenciaRetiro, @Valor, @VigenciaDesde, @Responsable, @IdAnterior, @HastaAnterior);
END;
COMMIT;

-- Resultado: lo que el backend resuelve del catálogo (sin variables del App Service).
-- Canal VENT, fila Retiro del canal y país de cada agencia activa (Agencia → Ciudad → País).
SELECT c.IdCanal, c.CodigoCanal, c.Estado AS EstadoCanal, t.CodigoTipo, t.Permitido,
       t.CodigoProcesamiento, t.CodigoMovimientoCaja, t.CodigoTipoAsiento, t.PrefijoComprobante,
       CASE WHEN c.Estado = 'A' AND t.Permitido = 1 AND t.CodigoMovimientoCaja = 'RETIRO'
             AND LEN(t.CodigoProcesamiento) = 6 THEN 'LISTO' ELSE 'REVISAR' END AS Resultado
FROM Canal.Canal c
LEFT JOIN Transacciones.TipoTransaccionCanal t ON t.IdCanal = c.IdCanal AND t.CodigoTipo = 'Retiro'
WHERE c.CodigoCanal = 'VENT';

SELECT a.IdAgencia, ci.Nombre AS Ciudad, p.CodigoPais, p.Estado AS EstadoPais,
       CASE WHEN p.Estado = 'A' THEN 'LISTO' ELSE 'REVISAR' END AS Resultado
FROM Organizacion.Agencia a
LEFT JOIN Catalogo.Ciudad ci ON ci.IdCiudad = a.IdCiudad
LEFT JOIN Catalogo.Paises p ON p.CodigoPais = ci.CodigoPais
WHERE a.Estado = 'A'
ORDER BY a.IdAgencia;
