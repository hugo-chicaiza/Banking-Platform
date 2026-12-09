/* E7-05 · Cobro de comisiones por el canal interno SIS (CooperativaDB).

   NO es una migración y NO se ejecuta automáticamente. Registra Cobro_Comision en SIS con el
   código de procesamiento institucional. Solo es necesario si hay comisiones vigentes que se
   cobran por SIS (depósito o retiro en VENT, transferencias): sin él, esas operaciones
   responden 503 COMISION_NO_CONFIGURADA. El depósito sin comisiones no lo necesita.
   Idempotente: no cambia un código ya registrado; si es distinto, se detiene. */
SET XACT_ABORT ON;
SET NOCOUNT ON;

/* ======================= DECISIONES (completar) ======================= */
DECLARE @Confirmar bit = 0;                       -- 1 para ejecutar
DECLARE @CodigoProcesamientoCobro char(6) = NULL; -- institucional, seis dígitos
/* ====================================================================== */

IF @Confirmar <> 1
    THROW 57790, 'Revise las decisiones y fije @Confirmar = 1.', 1;
IF DB_NAME() <> N'CooperativaDB'
    THROW 57791, 'Este script es para CooperativaDB.', 1;
IF @CodigoProcesamientoCobro IS NULL
   OR @CodigoProcesamientoCobro COLLATE Latin1_General_100_BIN2 LIKE '%[^0-9]%'
   OR LEN(@CodigoProcesamientoCobro) <> 6
    THROW 57794, 'El código de procesamiento debe tener seis dígitos.', 1;
IF COL_LENGTH(N'Transacciones.TipoTransaccionCanal', N'CodigoProcesamiento') IS NULL
    THROW 57796, 'Faltan migraciones E7 (202612011400).', 1;
IF NOT EXISTS (SELECT 1 FROM Canal.Canal WHERE CodigoCanal = 'SIS' AND Estado = 'A')
   OR NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion
                  WHERE CodigoTipo = 'Cobro_Comision' AND Estado = 'A' AND Naturaleza = 'D')
   OR NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WHERE Codigo = 'CUENTAS_COMISION')
    THROW 57798, 'Falta el canal SIS, el tipo Cobro_Comision o el asiento CUENTAS_COMISION.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal t WITH (UPDLOCK, HOLDLOCK)
           JOIN Canal.Canal c ON c.IdCanal = t.IdCanal AND c.CodigoCanal = 'SIS'
           WHERE t.CodigoTipo = 'Cobro_Comision' AND t.CodigoProcesamiento <> @CodigoProcesamientoCobro)
    THROW 57799, 'El cobro por SIS ya tiene otro código de procesamiento: revise antes de cambiarlo.', 1;
INSERT Transacciones.TipoTransaccionCanal
    (CodigoTipo, IdCanal, Permitido, CodigoProcesamiento, CodigoTipoAsiento, CodigoMovimientoCaja)
SELECT 'Cobro_Comision', c.IdCanal, 1, @CodigoProcesamientoCobro, 'CUENTAS_COMISION', NULL
FROM Canal.Canal c
WHERE c.CodigoCanal = 'SIS'
  AND NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal t WITH (UPDLOCK, HOLDLOCK)
                  WHERE t.CodigoTipo = 'Cobro_Comision' AND t.IdCanal = c.IdCanal);
COMMIT;

SELECT t.CodigoTipo, c.CodigoCanal, t.Permitido, t.CodigoProcesamiento, t.CodigoTipoAsiento
FROM Transacciones.TipoTransaccionCanal t JOIN Canal.Canal c ON c.IdCanal = t.IdCanal
WHERE c.CodigoCanal = 'SIS' AND t.CodigoTipo = 'Cobro_Comision';
