/* #456 · Revierte 202612150900: quita Contabilidad.AsientoDocumentoSoporte y la columna
   Glosa de MovimientosContables y AsientoManualLinea. Se pierden las glosas y los
   documentos guardados. Revertir antes el código de #456: la API lee estos objetos.
   Solo fuera de producción. Idempotente. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57456, 'Confirme la base destino (glosa y documento de soporte #456).', 1;

BEGIN TRANSACTION;

DROP TABLE IF EXISTS Contabilidad.AsientoDocumentoSoporte;
IF COL_LENGTH('Contabilidad.MovimientosContables', 'Glosa') IS NOT NULL
    ALTER TABLE Contabilidad.MovimientosContables DROP COLUMN Glosa;
IF COL_LENGTH('Contabilidad.AsientoManualLinea', 'Glosa') IS NOT NULL
    ALTER TABLE Contabilidad.AsientoManualLinea DROP COLUMN Glosa;

COMMIT TRANSACTION;
