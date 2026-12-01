/* E4-04 (#383) · Retira la configuración solo si no se ha usado. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57841, 'Confirme la base de seguridad (asientos manuales E4-04).', 1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Seguridad.SolicitudAprobacion WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoTransaccion IN ('CON-ASIENTO-MANUAL', 'CON-ASIENTO-REVERSO')
)
    THROW 57841, 'Existen solicitudes de asientos manuales; se conserva su historial.', 1;

DECLARE @Eventos table (CodigoEvento varchar(100) PRIMARY KEY);
INSERT INTO @Eventos VALUES
    ('CON_ASIENTO_MANUAL_ANULADO'), ('CON_ASIENTO_MANUAL_CREADO'),
    ('CON_ASIENTO_MANUAL_EDITADO');
IF EXISTS (
    SELECT 1
    FROM Auditoria.vw_Bitacora AS b
    JOIN @Eventos AS e ON e.CodigoEvento = b.CodigoEvento
)
    THROW 57841, 'Los eventos ya tienen registros en la bitacora.', 1;

DELETE FROM Seguridad.TransaccionesInterfaz
WHERE CodigoTransaccion IN ('CON-ASIENTO-MANUAL', 'CON-ASIENTO-REVERSO');
DELETE t FROM Auditoria.TipoEvento AS t
JOIN @Eventos AS e ON e.CodigoEvento = t.CodigoEvento;
COMMIT TRANSACTION;
