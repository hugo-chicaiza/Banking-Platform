/* E10-04 (#507) · Retira las tablas de redes solo si están vacías. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58410, 'Confirme CooperativaDB para E10-04.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'ATM.PartidaRed', N'U') IS NOT NULL AND EXISTS (SELECT 1 FROM ATM.PartidaRed)
    THROW 58412, 'Hay partidas de red registradas; se conserva su historial.', 1;
IF OBJECT_ID(N'ATM.LiquidacionRed', N'U') IS NOT NULL AND EXISTS (SELECT 1 FROM ATM.LiquidacionRed)
    THROW 58412, 'Hay liquidaciones de red registradas; se conserva su historial.', 1;
DROP TABLE IF EXISTS ATM.PartidaRed;
DROP TABLE IF EXISTS ATM.LiquidacionRed;
COMMIT TRANSACTION;
