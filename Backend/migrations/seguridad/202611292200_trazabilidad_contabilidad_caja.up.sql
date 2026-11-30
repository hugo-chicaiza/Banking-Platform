/* Catalogo E0-05 para las escrituras auditadas de Contabilidad y Caja. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57614, 'Confirme la base de seguridad.', 1;

BEGIN TRANSACTION;

DECLARE @Eventos table (
    CodigoEvento varchar(100) PRIMARY KEY,
    Modulo varchar(30),
    Severidad varchar(12),
    EnTransaccion bit
);
INSERT INTO @Eventos VALUES
    ('CON_CATALOGO_CARGADO', 'contabilidad', 'Sensible', 1),
    ('CON_CORTE_APROBADO', 'contabilidad', 'Sensible', 0),
    ('CON_CORTE_PREPARADO', 'contabilidad', 'Sensible', 0),
    ('CON_PLANTILLA_CREADA', 'contabilidad', 'Sensible', 1),
    ('RECHAZAR_DOTACION', 'caja', 'Sensible', 1),
    ('SOLICITAR_DOTACION', 'caja', 'Sensible', 1);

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
    THROW 57614, 'Un evento existe con otra definicion.', 1;

UPDATE Auditoria.TipoEvento SET EnTransaccion = 1
WHERE CodigoEvento IN (
    'CON_CATALOGO_IMPORTADO', 'CON_CUENTA_CREADA',
    'CON_CUENTA_EDITADA', 'CON_CUENTA_ESTADO'
);
COMMIT TRANSACTION;
