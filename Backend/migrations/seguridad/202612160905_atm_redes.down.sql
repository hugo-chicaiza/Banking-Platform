/* E10-04 (#507) · Retira la operación y los eventos de redes si no se usaron. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58420, 'Confirme la base de seguridad (redes E10-04).', 1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Seguridad.SolicitudAprobacion WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoTransaccion = 'CON-RED-LIQUIDAR'
)
    THROW 58420, 'Existen solicitudes de liquidacion de redes; se conserva su historial.', 1;

DECLARE @Eventos table (CodigoEvento varchar(100) PRIMARY KEY);
INSERT INTO @Eventos VALUES
    ('RED_LIQUIDACION_IMPORTADA'), ('RED_LIQUIDACION_APLICADA'), ('RED_DIFERENCIA');
IF EXISTS (
    SELECT 1 FROM Auditoria.vw_Bitacora AS b
    JOIN @Eventos AS e ON e.CodigoEvento = b.CodigoEvento
)
    THROW 58420, 'Los eventos ya tienen registros en la bitacora.', 1;

DELETE FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion = 'CON-RED-LIQUIDAR';
DELETE t FROM Auditoria.TipoEvento AS t
JOIN @Eventos AS e ON e.CodigoEvento = t.CodigoEvento;
COMMIT TRANSACTION;
