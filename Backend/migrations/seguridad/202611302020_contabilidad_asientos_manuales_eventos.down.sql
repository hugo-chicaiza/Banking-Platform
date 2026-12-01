/* E4-04 (#383) · Retira los eventos solo si no tienen registros en la bitácora. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57841, 'Confirme la base de seguridad (asientos manuales E4-04).', 1;

BEGIN TRANSACTION;
DECLARE @Eventos table (CodigoEvento varchar(100) PRIMARY KEY);
INSERT INTO @Eventos VALUES
    ('CON_ASIENTO_MANUAL_CONTABILIZADO'), ('CON_ASIENTO_MANUAL_ENVIADO'),
    ('CON_ASIENTO_MANUAL_REVERSADO'), ('CON_ASIENTO_REVERSO_SOLICITADO');
IF EXISTS (
    SELECT 1
    FROM Auditoria.vw_Bitacora AS b
    JOIN @Eventos AS e ON e.CodigoEvento = b.CodigoEvento
)
    THROW 57841, 'Los eventos ya tienen registros en la bitacora.', 1;

DELETE t FROM Auditoria.TipoEvento AS t
JOIN @Eventos AS e ON e.CodigoEvento = t.CodigoEvento;
COMMIT TRANSACTION;
