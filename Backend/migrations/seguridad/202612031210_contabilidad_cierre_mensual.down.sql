/* E4-07 (#385) · Retira la operación y los eventos del cierre mensual solo si no se
   han usado (sin solicitudes ni registros en la bitácora). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57890, 'Confirme la base de seguridad (cierre mensual E4-07).', 1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Seguridad.SolicitudAprobacion WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoTransaccion = 'CON-CIERRE-MENSUAL'
)
    THROW 57890, 'Existen solicitudes de cierre mensual; se conserva su historial.', 1;

DECLARE @Eventos table (
    CodigoEvento varchar(100) COLLATE SQL_Latin1_General_CP1_CI_AS PRIMARY KEY
);
INSERT INTO @Eventos VALUES
    ('CON_CIERRE_MENSUAL'), ('CON_CIERRE_MENSUAL_BLOQUEADO'),
    ('CON_CIERRE_MENSUAL_SOLICITADO');
IF EXISTS (
    SELECT 1
    FROM Auditoria.vw_Bitacora AS b
    JOIN @Eventos AS e ON e.CodigoEvento = b.CodigoEvento
)
    THROW 57890, 'Los eventos ya tienen registros en la bitacora.', 1;

DELETE FROM Seguridad.TransaccionesInterfaz
WHERE CodigoTransaccion = 'CON-CIERRE-MENSUAL';
DELETE t FROM Auditoria.TipoEvento AS t
JOIN @Eventos AS e ON e.CodigoEvento = t.CodigoEvento;
COMMIT TRANSACTION;
