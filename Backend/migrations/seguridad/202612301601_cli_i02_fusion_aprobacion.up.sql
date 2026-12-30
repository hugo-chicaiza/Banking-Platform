-- multientidad: una-vez
/* #933 · Unir dos fichas de la misma persona pasa por la cola de aprobaciones. Los dos catálogos
   son comunes a todas las cooperativas. */
SET XACT_ABORT ON;
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58459, N'Confirme SeguridadDB como destino.', 1;
BEGIN TRANSACTION;
IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH(UPDLOCK,HOLDLOCK)
               WHERE CodigoTransaccion='CLI-FUSION')
    INSERT Seguridad.TransaccionesInterfaz
        (CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion,EsSensible,Estado)
    VALUES ('CLI-FUSION',N'Unir fichas repetidas de un cliente','Clientes','cooperativa',
            N'["ADMIN","ASESOR","SUPERVISOR"]',N'clientes:aprobar',1,'A');
IF NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK) WHERE CodigoEvento='CLI_FUSION')
    INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
    VALUES ('CLI_FUSION','clientes','Sensible',1);
-- La reversa conserva inactivo lo que tiene historial
UPDATE Seguridad.TransaccionesInterfaz SET Estado='A' WHERE CodigoTransaccion='CLI-FUSION' AND Estado='I';
UPDATE Auditoria.TipoEvento SET Estado='A' WHERE CodigoEvento='CLI_FUSION' AND Estado='I';
COMMIT TRANSACTION;
