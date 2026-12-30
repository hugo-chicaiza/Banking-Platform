-- multientidad: por-entidad
/* #845 · Retira los valores iniciales de la entidad solo si nadie los cambió. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
DECLARE @entidad smallint = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'));
IF @entidad IS NULL
    THROW 57950, N'Falta la entidad de la migracion.', 1;
DECLARE @valores TABLE (IdParametroValor int PRIMARY KEY, Inicial bit NOT NULL);
BEGIN TRANSACTION;
INSERT @valores (IdParametroValor, Inicial)
SELECT v.IdParametroValor,
       CASE WHEN v.IdAgencia IS NULL AND v.CreadoPor IS NULL AND v.IdSolicitud IS NULL
             AND v.VigenciaDesde = '20260101' AND v.VigenciaHasta IS NULL AND v.Estado = 'A'
            THEN 1 ELSE 0 END
FROM Parametros.ParametroValor AS v WITH (UPDLOCK, HOLDLOCK)
JOIN Parametros.Parametro AS p ON p.IdParametro = v.IdParametro
WHERE v.IdEntidad = @entidad
  AND p.Clave IN ('FUNCION_TRANSACCION_INUSUAL', 'TRX_INUSUAL_MULTIPLO', 'TRX_INUSUAL_VENTANA_DIAS',
                  'TRX_INUSUAL_MINIMO_HISTORIAL', 'TRX_INUSUAL_MONTO_MINIMO',
                  'TRX_INUSUAL_MONTO_SIN_HISTORIAL', 'TRX_INUSUAL_PLAZO_HORAS');
IF EXISTS (SELECT 1 FROM @valores WHERE Inicial = 0)
    THROW 57952, N'Los parametros de operaciones inusuales tienen valores institucionales.', 1;
DELETE v FROM Parametros.ParametroValor AS v
JOIN @valores AS i ON i.IdParametroValor = v.IdParametroValor;
COMMIT TRANSACTION;
