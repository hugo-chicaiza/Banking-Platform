/* E4-08 (#386) · Retira el parámetro si nadie confirmó el inicio; con valores se conserva. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57919, 'Falta confirmar la base destino del inicio sin apertura.', 1;

DELETE p FROM Parametros.Parametro AS p
WHERE p.Clave = 'CON_INICIO_SIN_APERTURA'
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor AS v WHERE v.IdParametro = p.IdParametro);
