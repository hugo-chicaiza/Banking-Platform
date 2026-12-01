/* E4-04 (#383) · Retira los asientos manuales solo si nunca se usaron. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57840, 'Confirme la base destino (asientos manuales E4-04).', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Contabilidad.AsientoManualLinea', N'U') IS NOT NULL
   AND EXISTS (SELECT 1 FROM Contabilidad.AsientoManualLinea WITH (UPDLOCK, HOLDLOCK))
    THROW 57840, 'Hay lineas de asientos manuales. Se conserva el historico.', 1;
IF OBJECT_ID(N'Contabilidad.AsientoManualAnulacion', N'U') IS NOT NULL
   AND EXISTS (SELECT 1 FROM Contabilidad.AsientoManualAnulacion WITH (UPDLOCK, HOLDLOCK))
    THROW 57840, 'Hay anulaciones de asientos manuales. Se conserva el historico.', 1;

DECLARE @tipo int = (SELECT CONVERT(int, value) FROM sys.extended_properties
                     WHERE class = 0 AND name = N'E404_TipoAsientoManual');
IF @tipo IS NOT NULL
   AND (EXISTS (SELECT 1 FROM Contabilidad.AsientoContable WITH (UPDLOCK, HOLDLOCK)
                WHERE IdTipoAsiento = @tipo)
        OR EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsiento WHERE IdTipoAsiento = @tipo))
    THROW 57840, 'El tipo ASIENTO_MANUAL tiene asientos o plantillas. Se conserva.', 1;

DROP TABLE IF EXISTS Contabilidad.AsientoManualAnulacion;
DROP TABLE IF EXISTS Contabilidad.AsientoManualLinea;
DROP SEQUENCE IF EXISTS Contabilidad.SeqBorradorAsiento;
IF @tipo IS NOT NULL
BEGIN
    DELETE FROM Contabilidad.TiposAsiento
    WHERE IdTipoAsiento = @tipo AND Codigo = 'ASIENTO_MANUAL';
    EXEC sys.sp_dropextendedproperty @name = N'E404_TipoAsientoManual';
END;
COMMIT TRANSACTION;
