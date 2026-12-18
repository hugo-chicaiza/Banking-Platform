/* Reversa de ATM-CUADRE-REINGRESO y su evento/regla de auditoria (solo si no se usaron). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58430, 'Confirme la base de seguridad (alarma integridad ATM).', 1;

BEGIN TRANSACTION;

IF EXISTS (
    SELECT 1 FROM Seguridad.SolicitudAprobacion WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoTransaccion = 'ATM-CUADRE-REINGRESO'
)
    THROW 58430, 'Existen solicitudes de reingreso de cuadre ATM; se conserva su historial.', 1;

IF OBJECT_ID(N'Auditoria.vw_Bitacora', N'V') IS NOT NULL
   AND EXISTS (
       SELECT 1 FROM Auditoria.vw_Bitacora
       WHERE CodigoEvento = 'ATM_CUADRE_REINGRESO'
   )
    THROW 58430, 'El evento ATM_CUADRE_REINGRESO ya tiene registros en la bitacora.', 1;

IF OBJECT_ID(N'Auditoria.ReglaAlerta', N'U') IS NOT NULL
    DELETE FROM Auditoria.ReglaAlerta WHERE Codigo = 'ATM_CUADRE_ALARMA_INTEGRIDAD';

DELETE FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion = 'ATM-CUADRE-REINGRESO';
DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento = 'ATM_CUADRE_REINGRESO';

COMMIT TRANSACTION;
