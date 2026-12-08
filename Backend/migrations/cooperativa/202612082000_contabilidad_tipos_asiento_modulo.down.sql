/* E2-04 (#373) · Revierte 202612082000: quita CK_TiposAsiento_Modulo,
   DF_TiposAsiento_RequiereAprobacion y las columnas Modulo y RequiereAprobacion de
   Contabilidad.TiposAsiento. Se pierden los valores guardados en esas columnas.
   Revertir antes el código de E2-04: la API lee las dos columnas. Solo fuera de
   producción. Idempotente. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57373, 'Confirme la base destino (tipos de asiento E2-04).', 1;
IF OBJECT_ID(N'Contabilidad.TiposAsiento', N'U') IS NULL
    THROW 57373, 'Falta Contabilidad.TiposAsiento.', 1;

BEGIN TRANSACTION;

IF OBJECT_ID(N'Contabilidad.CK_TiposAsiento_Modulo', N'C') IS NOT NULL
    ALTER TABLE Contabilidad.TiposAsiento DROP CONSTRAINT CK_TiposAsiento_Modulo;
IF OBJECT_ID(N'Contabilidad.DF_TiposAsiento_RequiereAprobacion', N'D') IS NOT NULL
    ALTER TABLE Contabilidad.TiposAsiento DROP CONSTRAINT DF_TiposAsiento_RequiereAprobacion;
IF COL_LENGTH('Contabilidad.TiposAsiento', 'Modulo') IS NOT NULL
    ALTER TABLE Contabilidad.TiposAsiento DROP COLUMN Modulo;
IF COL_LENGTH('Contabilidad.TiposAsiento', 'RequiereAprobacion') IS NOT NULL
    ALTER TABLE Contabilidad.TiposAsiento DROP COLUMN RequiereAprobacion;

COMMIT TRANSACTION;
