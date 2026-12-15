/* E10-01 · Transferencias desde el ATM entre cuentas del mismo propietario (CooperativaDB).
   Habilita Transferencia_Enviada/Recibida en el canal ATM y fija su tope parametrizable.
   Repetible: no duplica filas ni pisa un tope ya ajustado por la institución. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57610,'Falta confirmar la base destino de E10.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57610,'La migracion requiere CooperativaDB.',1;
IF OBJECT_ID(N'Parametros.LimiteOperacion',N'U') IS NULL THROW 57611,'Falta Parametros.LimiteOperacion.',1;
IF NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo='Transferencia_Enviada' AND Naturaleza='D' AND Estado='A')
 THROW 57611,'Falta el tipo Transferencia_Enviada.',1;
IF NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo='Transferencia_Recibida' AND Naturaleza='C' AND Estado='A')
 THROW 57611,'Falta el tipo Transferencia_Recibida.',1;
IF NOT EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsiento WHERE CodigoPlantilla='CUENTAS_TRANSFERENCIA_INTERNA' AND Estado=1)
 THROW 57611,'Falta la plantilla CUENTAS_TRANSFERENCIA_INTERNA.',1;
BEGIN TRANSACTION;

/* Catálogo del canal ATM: código de procesamiento 40xxxx (transferencia entre cuentas del titular). */
INSERT INTO Transacciones.TipoTransaccionCanal
    (CodigoTipo, IdCanal, Permitido, CodigoProcesamiento, CodigoTipoAsiento, CodigoMovimientoCaja, PrefijoComprobante)
SELECT v.CodigoTipo, c.IdCanal, 1, '400000', 'CUENTAS_TRANSFERENCIA_INTERNA', NULL, 'ATM'
FROM (VALUES ('Transferencia_Enviada'), ('Transferencia_Recibida')) v(CodigoTipo)
CROSS JOIN Canal.Canal c
WHERE c.CodigoCanal = 'ATM'
  AND NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal t
                  WHERE t.CodigoTipo = v.CodigoTipo AND t.IdCanal = c.IdCanal);

/* Tope parametrizable por ATM (E1-11): máximo por operación 500 y diario 1000 USD.
   Sin umbral de segunda persona (el cajero no tiene a quién pedirla) ni grupo ni agencia.
   Se ajusta por la cola de límites; el cupo del canal (ProductoCanalCupo) sigue aplicando
   y el más estricto manda. */
INSERT INTO Parametros.LimiteOperacion
    (CodigoTipoTransaccion, IdCanal, GrupoID, IdAgencia, MontoRequiereAprobacion,
     MontoMaximoOperacion, MontoMaximoDiario, VigenciaDesde, Estado)
SELECT 'Transferencia_Enviada', c.IdCanal, NULL, NULL, NULL, 500.00, 1000.00, '2026-01-01', 'A'
FROM Canal.Canal c
WHERE c.CodigoCanal = 'ATM'
  AND NOT EXISTS (SELECT 1 FROM Parametros.LimiteOperacion l
                  WHERE l.CodigoTipoTransaccion = 'Transferencia_Enviada'
                    AND l.IdCanal = c.IdCanal AND l.GrupoID IS NULL AND l.IdAgencia IS NULL AND l.Estado = 'A');
COMMIT TRANSACTION;
