/* E10-04 (#507) · Retira tipos y plantillas de redes solo si ningún asiento los usó. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58410, 'Confirme CooperativaDB para E10-04.', 1;
BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Contabilidad.AsientoContable a
           JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento = a.IdTipoAsiento
           WHERE t.Codigo IN ('RED_CONSUMO_PROPIO', 'RED_CONSUMO_AJENO', 'RED_LIQUIDACION'))
    THROW 58412, 'Hay asientos de redes; se conserva su historial.', 1;
DELETE d FROM Contabilidad.PlantillaAsientoDetalle d
JOIN Contabilidad.PlantillaAsiento p ON p.IdPlantillaAsiento = d.IdPlantillaAsiento
WHERE p.CodigoPlantilla IN ('RED_CONSUMO_PROPIO', 'RED_CONSUMO_AJENO', 'RED_LIQUIDACION');
DELETE FROM Contabilidad.PlantillaAsiento
WHERE CodigoPlantilla IN ('RED_CONSUMO_PROPIO', 'RED_CONSUMO_AJENO', 'RED_LIQUIDACION');
DELETE FROM Contabilidad.ConceptoContable
WHERE CodigoConcepto IN ('RED_CONSUMO_PROPIO', 'RED_CONSUMO_AJENO', 'RED_LIQUIDACION');
DELETE FROM Contabilidad.TiposAsiento
WHERE Codigo IN ('RED_CONSUMO_PROPIO', 'RED_CONSUMO_AJENO', 'RED_LIQUIDACION');
COMMIT TRANSACTION;
