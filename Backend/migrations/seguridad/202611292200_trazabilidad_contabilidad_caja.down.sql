/* Revierte el catalogo solo si los eventos nuevos carecen de historial entregado. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57614, 'Confirme la base de seguridad.', 1;

BEGIN TRANSACTION;

DECLARE @Eventos table (CodigoEvento varchar(100) PRIMARY KEY);
INSERT INTO @Eventos VALUES
    ('CON_CATALOGO_CARGADO'), ('CON_CORTE_APROBADO'), ('CON_CORTE_PREPARADO'),
    ('CON_PLANTILLA_CREADA'), ('RECHAZAR_DOTACION'), ('SOLICITAR_DOTACION');
IF EXISTS (
    SELECT 1
    FROM Auditoria.vw_Bitacora AS b
    JOIN @Eventos AS e ON e.CodigoEvento = b.CodigoEvento
)
    THROW 57614, 'Los eventos ya tienen registros en la bitacora.', 1;

DELETE t FROM Auditoria.TipoEvento AS t
JOIN @Eventos AS e ON e.CodigoEvento = t.CodigoEvento;
UPDATE Auditoria.TipoEvento SET EnTransaccion = 0
WHERE CodigoEvento IN (
    'CON_CATALOGO_IMPORTADO', 'CON_CUENTA_CREADA',
    'CON_CUENTA_EDITADA', 'CON_CUENTA_ESTADO'
);
COMMIT TRANSACTION;
