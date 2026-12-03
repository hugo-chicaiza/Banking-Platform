/* E4-09 (#506) · Parámetros E0-09 del Seguro de Depósitos, SIN valor.
   - SEGURO_DEPOSITOS_PRIMA_FIJA y SEGURO_DEPOSITOS_PRIMA_VARIABLE: tasas anuales en
     porcentaje; la prima del mes usa la doceava parte (base x tasa / 100 / 12).
   - SEGURO_DEPOSITOS_COBERTURA: monto cubierto por depositante, en USD.
   Los valores los fija la Junta y los registra el contador por E0-09 (con vigencia y
   aprobación). Mientras no haya valor vigente, la consulta del mes responde 409
   PARAMETRO_SIN_VALOR. No hay tabla de cálculo: la idempotencia de los asientos del mes
   la da la clave de evento del motor (CON_PRIMA_SEGURO_DEPOSITOS:AAAA-MM).
   Idempotente: se detiene si una clave existe con otra definición.
   Intercalación de la tabla variable: Clave y TipoDato son Latin1_General_100_BIN2; Modulo,
   Descripcion y Unidad usan la de la base, SQL_Latin1_General_CP1_CI_AS. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57891, 'Confirme la base destino (Seguro de Depositos E4-09).', 1;
IF OBJECT_ID(N'Parametros.Parametro', N'U') IS NULL
    THROW 57891, 'Falta el catalogo de parametros (E0-09).', 1;

BEGIN TRANSACTION;

DECLARE @Parametros table (
    Clave varchar(60) COLLATE Latin1_General_100_BIN2 PRIMARY KEY,
    Modulo varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS,
    Descripcion nvarchar(250) COLLATE SQL_Latin1_General_CP1_CI_AS,
    TipoDato varchar(10) COLLATE Latin1_General_100_BIN2,
    Unidad varchar(15) COLLATE SQL_Latin1_General_CP1_CI_AS,
    ValorMinimo decimal(19, 4),
    ValorMaximo decimal(19, 4)
);
INSERT INTO @Parametros VALUES
    ('SEGURO_DEPOSITOS_PRIMA_FIJA', 'Contabilidad',
     N'Seguro de Depósitos: prima fija, porcentaje anual; el mes usa la doceava parte',
     'Decimal', 'Porcentaje', 0, 100),
    ('SEGURO_DEPOSITOS_PRIMA_VARIABLE', 'Contabilidad',
     N'Seguro de Depósitos: prima variable, porcentaje anual; el mes usa la doceava parte',
     'Decimal', 'Porcentaje', 0, 100),
    ('SEGURO_DEPOSITOS_COBERTURA', 'Contabilidad',
     N'Seguro de Depósitos: monto cubierto por depositante',
     'Decimal', 'USD', 0, NULL);

INSERT Parametros.Parametro
    (Clave, Modulo, Descripcion, TipoDato, Unidad, ValorMinimo, ValorMaximo,
     EsSensible, AdmiteAgencia)
SELECT s.Clave, s.Modulo, s.Descripcion, s.TipoDato, s.Unidad, s.ValorMinimo,
       s.ValorMaximo, 0, 0
FROM @Parametros AS s
WHERE NOT EXISTS (
    SELECT 1 FROM Parametros.Parametro AS p WITH (UPDLOCK, HOLDLOCK)
    WHERE p.Clave = s.Clave
);
IF EXISTS (
    SELECT s.Clave, s.Modulo, s.TipoDato, s.Unidad, s.ValorMinimo, s.ValorMaximo,
           CONVERT(bit, 0), CONVERT(bit, 0), CONVERT(char(1), 'A')
    FROM @Parametros AS s
    EXCEPT
    SELECT Clave, Modulo, TipoDato, Unidad, ValorMinimo, ValorMaximo,
           EsSensible, AdmiteAgencia, Estado
    FROM Parametros.Parametro
)
    THROW 57891, 'Un parametro del Seguro de Depositos existe con otra definicion.', 1;

COMMIT TRANSACTION;
