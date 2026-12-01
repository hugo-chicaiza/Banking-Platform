/* E4-04 (#383) · Eventos del envío, la contabilización y el reverso de asientos
   manuales. El envío y la solicitud de reverso se auditan al terminar (EnTransaccion
   = 0); la contabilización y el reverso los escribe E0-08 en la transacción que aplica
   la solicitud (EnTransaccion = 1). Idempotente. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57841, 'Confirme la base de seguridad (asientos manuales E4-04).', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57841, 'Falta el catalogo de auditoria.', 1;

BEGIN TRANSACTION;

DECLARE @Eventos table (
    CodigoEvento varchar(100) PRIMARY KEY,
    Modulo varchar(30),
    Severidad varchar(12),
    EnTransaccion bit
);
INSERT INTO @Eventos VALUES
    ('CON_ASIENTO_MANUAL_CONTABILIZADO', 'contabilidad', 'Sensible', 1),
    ('CON_ASIENTO_MANUAL_ENVIADO', 'contabilidad', 'Sensible', 0),
    ('CON_ASIENTO_MANUAL_REVERSADO', 'contabilidad', 'Sensible', 1),
    ('CON_ASIENTO_REVERSO_SOLICITADO', 'contabilidad', 'Sensible', 0);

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
    THROW 57841, 'Un evento de asientos manuales existe con otra definicion.', 1;

COMMIT TRANSACTION;
