SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 58220,N'Confirme la base destino interbancaria.',1;
BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Seguridad.SolicitudAprobacion WITH(UPDLOCK,HOLDLOCK)
           WHERE CodigoTransaccion IN ('TIB-MONETARIA','TIB-ORDEN'))
    OR EXISTS (SELECT 1 FROM Seguridad.InterbancariaCorrelacion WITH(UPDLOCK,HOLDLOCK)
               WHERE Operacion IN ('TIB-MONETARIA','TIB-ORDEN'))
    OR EXISTS (SELECT 1 FROM Sistema.TareaEjecucion WITH(UPDLOCK,HOLDLOCK) WHERE Codigo='TIB_RECUPERACION')
    THROW 58223,N'Hay aprobaciones o historial de recuperación que deben preservarse.',1;
DELETE FROM Sistema.Tarea WHERE Codigo='TIB_RECUPERACION' AND Modulo='Interbancarias';
DELETE FROM Seguridad.TransaccionesInterfaz WHERE Modulo='Interbancarias'
    AND ((CodigoTransaccion='TIB-MONETARIA' AND PermisoAprobacion='tib-monetaria:aprobar')
         OR (CodigoTransaccion='TIB-ORDEN' AND PermisoAprobacion='tib-orden:aprobar'));
COMMIT TRANSACTION;
