-- multientidad: por-entidad
/* #845 · Valores iniciales de cada entidad. La función nace apagada: crearla no habilita nada. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
DECLARE @entidad smallint = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'));
IF @entidad IS NULL
    THROW 57950, N'Falta la entidad de la migracion.', 1;
BEGIN TRANSACTION;
INSERT Parametros.ParametroValor (IdEntidad, IdParametro, Valor, VigenciaDesde, CreadoPor)
SELECT @entidad, p.IdParametro, i.Valor, '20260101', NULL
FROM (VALUES
    ('FUNCION_TRANSACCION_INUSUAL', N'false'),
    ('TRX_INUSUAL_MULTIPLO', N'5'),
    ('TRX_INUSUAL_VENTANA_DIAS', N'90'),
    ('TRX_INUSUAL_MINIMO_HISTORIAL', N'5'),
    ('TRX_INUSUAL_MONTO_MINIMO', N'500'),
    ('TRX_INUSUAL_MONTO_SIN_HISTORIAL', N'300'),
    ('TRX_INUSUAL_PLAZO_HORAS', N'24')
) AS i(Clave, Valor)
JOIN Parametros.Parametro AS p ON p.Clave = i.Clave COLLATE Latin1_General_100_BIN2
WHERE NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor AS v WITH (UPDLOCK, HOLDLOCK)
                  WHERE v.IdParametro = p.IdParametro AND v.IdEntidad = @entidad);
COMMIT TRANSACTION;
