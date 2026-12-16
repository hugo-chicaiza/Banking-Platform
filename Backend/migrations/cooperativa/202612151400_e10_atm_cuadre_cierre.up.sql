/* E10-03 · Cierre de cuadres de ATM con resolución (CON_DIFERENCIA -> EN_REVISION -> CERRADO).
   CooperativaDB. Añade quién cierra, cuándo y la resolución a ATM.CuadreATM; no toca montos
   ni asientos. IdCerradoPor debe ser distinto de quien hizo el arqueo (IdAutorizadoPor).
   Idempotente. Reversión: .down.sql. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57620,'Falta confirmar la base destino del cierre de cuadres ATM.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57620,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
IF COL_LENGTH(N'ATM.CuadreATM',N'ResolucionCierre') IS NULL
    ALTER TABLE ATM.CuadreATM ADD ResolucionCierre varchar(500) NULL;
IF COL_LENGTH(N'ATM.CuadreATM',N'IdCerradoPor') IS NULL
    ALTER TABLE ATM.CuadreATM ADD IdCerradoPor int NULL;
IF COL_LENGTH(N'ATM.CuadreATM',N'FechaHoraCierre') IS NULL
    ALTER TABLE ATM.CuadreATM ADD FechaHoraCierre datetime2 NULL;
IF OBJECT_ID(N'ATM.CK_CuadreATM_Cierre',N'C') IS NULL
    EXEC(N'ALTER TABLE ATM.CuadreATM WITH NOCHECK ADD CONSTRAINT CK_CuadreATM_Cierre CHECK (
        IdCerradoPor IS NULL OR (IdCerradoPor <> IdAutorizadoPor AND ResolucionCierre IS NOT NULL
            AND FechaHoraCierre IS NOT NULL AND EstadoCuadre = ''CERRADO''))');
COMMIT TRANSACTION;
