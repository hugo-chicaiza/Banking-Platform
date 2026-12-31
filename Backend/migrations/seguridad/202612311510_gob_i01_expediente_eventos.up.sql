-- multientidad: una-vez
/* GOB-I01: eventos de auditoria del expediente. Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58301, N'Confirme SeguridadDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES ('ORG_EXPEDIENTE_CONSULTADO', 'organizacion', 'Informativo', 0),
             ('ORG_DECLARACION_REGISTRADA', 'organizacion', 'Sensible', 1),
             ('ORG_PARENTESCO_REGISTRADO', 'organizacion', 'Sensible', 1),
             ('ORG_PARENTESCO_ANULADO', 'organizacion', 'Sensible', 1),
             ('ORG_DOCUMENTO_CARGADO', 'organizacion', 'Sensible', 1),
             ('ORG_DOCUMENTO_ANULADO', 'organizacion', 'Sensible', 1),
             ('ORG_DOCUMENTO_DESCARGADO', 'organizacion', 'Sensible', 1))
    AS e(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
                  WHERE CodigoEvento = e.CodigoEvento);

/* Tras una reversion con uso quedaron desactivados */
UPDATE Auditoria.TipoEvento SET Estado = 'A'
WHERE Estado <> 'A' AND CodigoEvento IN
    ('ORG_EXPEDIENTE_CONSULTADO',
    'ORG_DECLARACION_REGISTRADA',
    'ORG_PARENTESCO_REGISTRADO',
    'ORG_PARENTESCO_ANULADO',
    'ORG_DOCUMENTO_CARGADO',
    'ORG_DOCUMENTO_ANULADO',
    'ORG_DOCUMENTO_DESCARGADO');

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
