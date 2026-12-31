-- multientidad: una-vez
/* GOB-I01: eventos de auditoria de los organos de gobierno. Repetible. */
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
    THROW 58284, N'Confirme SeguridadDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES ('ORG_GOBIERNO_CONSULTADO', 'organizacion', 'Informativo', 0),
             ('ORG_ORGANO_CREADO', 'organizacion', 'Sensible', 1),
             ('ORG_MIEMBRO_CREADO', 'organizacion', 'Sensible', 1),
             ('ORG_MIEMBRO_HABILITADO', 'organizacion', 'Sensible', 1),
             ('ORG_MIEMBRO_CESADO', 'organizacion', 'Sensible', 1),
             ('ORG_MIEMBRO_ANULADO', 'organizacion', 'Sensible', 1),
             ('ORG_DIGNIDAD_DESIGNADA', 'organizacion', 'Sensible', 1),
             ('ORG_DIGNIDAD_CESADA', 'organizacion', 'Sensible', 1))
    AS e(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
                  WHERE CodigoEvento = e.CodigoEvento);

/* Tras una reversion con uso quedaron desactivados */
UPDATE Auditoria.TipoEvento SET Estado = 'A'
WHERE Estado <> 'A' AND CodigoEvento IN
    ('ORG_GOBIERNO_CONSULTADO',
    'ORG_ORGANO_CREADO',
    'ORG_MIEMBRO_CREADO',
    'ORG_MIEMBRO_HABILITADO',
    'ORG_MIEMBRO_CESADO',
    'ORG_MIEMBRO_ANULADO',
    'ORG_DIGNIDAD_DESIGNADA',
    'ORG_DIGNIDAD_CESADA');

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
