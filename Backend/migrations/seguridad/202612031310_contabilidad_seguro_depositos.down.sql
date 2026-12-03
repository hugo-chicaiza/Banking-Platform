/* E4-09 (#506) · Retira el evento del Seguro de Depósitos solo si no tiene registros
   en la bitácora. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57892, 'Confirme la base de seguridad (Seguro de Depositos E4-09).', 1;

BEGIN TRANSACTION;

DECLARE @Eventos table (
    CodigoEvento varchar(100) COLLATE SQL_Latin1_General_CP1_CI_AS PRIMARY KEY
);
INSERT INTO @Eventos VALUES ('CON_PRIMA_SEGURO_DEPOSITOS');
IF EXISTS (
    SELECT 1
    FROM Auditoria.vw_Bitacora AS b
    JOIN @Eventos AS e ON e.CodigoEvento = b.CodigoEvento
)
    THROW 57892, 'El evento ya tiene registros en la bitacora.', 1;

DELETE t FROM Auditoria.TipoEvento AS t
JOIN @Eventos AS e ON e.CodigoEvento = t.CodigoEvento;
COMMIT TRANSACTION;
