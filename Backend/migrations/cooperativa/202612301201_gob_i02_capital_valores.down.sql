-- multientidad: por-entidad
/* GOB-I02 · Retira los valores iniciales solo si nadie los cambió. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme la base destino de GOB-I02.', 1;
DECLARE @entidad smallint = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'));
IF @entidad IS NULL
    THROW 57990, N'Falta la entidad de la migración.', 1;
BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Parametros.ParametroValor AS v WITH (UPDLOCK, HOLDLOCK)
    JOIN Parametros.Parametro AS p ON p.IdParametro = v.IdParametro
    WHERE v.IdEntidad = @entidad
      AND p.Clave IN ('CTA_CAPITAL_SOCIAL_MINIMO', 'CTA_CAPITAL_MINIMO_EXENTO')
      AND NOT (v.IdAgencia IS NULL AND v.CreadoPor IS NULL AND v.IdSolicitud IS NULL
               AND v.VigenciaDesde = '20260101' AND v.VigenciaHasta IS NULL AND v.Estado = 'A'))
    THROW 57994, N'El capital mínimo tiene valores institucionales.', 1;
DELETE v FROM Parametros.ParametroValor AS v
JOIN Parametros.Parametro AS p ON p.IdParametro = v.IdParametro
WHERE v.IdEntidad = @entidad
  AND p.Clave IN ('CTA_CAPITAL_SOCIAL_MINIMO', 'CTA_CAPITAL_MINIMO_EXENTO');
COMMIT TRANSACTION;
