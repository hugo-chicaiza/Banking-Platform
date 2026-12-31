-- multientidad: por-entidad
/* #845 · Cantidad mínima inicial de cada entidad. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58470, N'Confirme la base destino.', 1;
DECLARE @entidad smallint = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'));
IF @entidad IS NULL
    THROW 58470, N'Falta la entidad de la migracion.', 1;
BEGIN TRANSACTION;
INSERT Parametros.ParametroValor (IdEntidad, IdParametro, Valor, VigenciaDesde, CreadoPor)
SELECT @entidad, p.IdParametro, N'10', '20260101', NULL
FROM Parametros.Parametro AS p
WHERE p.Clave = 'TRX_INUSUAL_CANTIDAD_MINIMA'
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor AS v WITH (UPDLOCK, HOLDLOCK)
                  WHERE v.IdParametro = p.IdParametro AND v.IdEntidad = @entidad);
COMMIT TRANSACTION;
