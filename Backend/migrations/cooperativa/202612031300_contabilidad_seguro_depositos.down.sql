/* E4-09 (#506) · Retira los parámetros del Seguro de Depósitos solo si nadie les
   registró valor (ni vigente ni histórico). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57891, 'Confirme la base destino (Seguro de Depositos E4-09).', 1;

BEGIN TRANSACTION;

DECLARE @Claves table (
    Clave varchar(60) COLLATE Latin1_General_100_BIN2 PRIMARY KEY
);
INSERT INTO @Claves VALUES
    ('SEGURO_DEPOSITOS_PRIMA_FIJA'), ('SEGURO_DEPOSITOS_PRIMA_VARIABLE'),
    ('SEGURO_DEPOSITOS_COBERTURA');

IF EXISTS (
    SELECT 1
    FROM Parametros.ParametroValor AS v WITH (UPDLOCK, HOLDLOCK)
    JOIN Parametros.Parametro AS p ON p.IdParametro = v.IdParametro
    JOIN @Claves AS c ON c.Clave = p.Clave
)
    THROW 57891, 'Los parametros del Seguro de Depositos ya tienen valores; se conservan.', 1;

DELETE p FROM Parametros.Parametro AS p
JOIN @Claves AS c ON c.Clave = p.Clave;
COMMIT TRANSACTION;
