-- multientidad: por-entidad
/* GOB-I02 · Capital mínimo de cada entidad y su exención, que nace apagada. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme la base destino de GOB-I02.', 1;
DECLARE @entidad smallint = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'));
IF @entidad IS NULL
    THROW 57990, N'Falta la entidad de la migración.', 1;
BEGIN TRANSACTION;
INSERT Parametros.ParametroValor (IdEntidad, IdParametro, Valor, VigenciaDesde, CreadoPor)
SELECT @entidad, p.IdParametro, i.Valor, '20260101', NULL
FROM (VALUES ('CTA_CAPITAL_SOCIAL_MINIMO', N'200000'),
             ('CTA_CAPITAL_MINIMO_EXENTO', N'false')) AS i(Clave, Valor)
JOIN Parametros.Parametro AS p ON p.Clave = i.Clave COLLATE Latin1_General_100_BIN2
WHERE NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor AS v WITH (UPDLOCK, HOLDLOCK)
                  WHERE v.IdParametro = p.IdParametro AND v.IdEntidad = @entidad);
COMMIT TRANSACTION;
