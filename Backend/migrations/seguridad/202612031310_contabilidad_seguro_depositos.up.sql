/* E4-09 (#506) · Evento de auditoría de los asientos del Seguro de Depósitos.
   CON_PRIMA_SEGURO_DEPOSITOS lo escribirá el paso del cierre diario del último día
   contable del mes, dentro de la transacción que cierra el día (EnTransaccion = 1).
   Idempotente: se detiene si el evento existe con otra definición.
   Intercalación de la tabla variable: la de Auditoria.TipoEvento,
   SQL_Latin1_General_CP1_CI_AS. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57892, 'Confirme la base de seguridad (Seguro de Depositos E4-09).', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57892, 'Falta el catalogo de auditoria.', 1;

BEGIN TRANSACTION;

DECLARE @Eventos table (
    CodigoEvento varchar(100) COLLATE SQL_Latin1_General_CP1_CI_AS PRIMARY KEY,
    Modulo varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS,
    Severidad varchar(12) COLLATE SQL_Latin1_General_CP1_CI_AS,
    EnTransaccion bit
);
INSERT INTO @Eventos VALUES
    ('CON_PRIMA_SEGURO_DEPOSITOS', 'contabilidad', 'Sensible', 1);

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM @Eventos AS e
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento AS t WITH (UPDLOCK, HOLDLOCK)
    WHERE t.CodigoEvento = e.CodigoEvento
);
IF EXISTS (
    SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion FROM @Eventos AS e
    EXCEPT
    SELECT CodigoEvento, Modulo, Severidad, EnTransaccion
    FROM Auditoria.TipoEvento WHERE Estado = 'A'
)
    THROW 57892, 'El evento del Seguro de Depositos existe con otra definicion.', 1;

COMMIT TRANSACTION;
