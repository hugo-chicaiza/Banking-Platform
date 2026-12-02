SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='CAJA-MONETARIA')
    INSERT Seguridad.TransaccionesInterfaz (
        CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion
    ) VALUES ('CAJA-MONETARIA',N'Autorizar operacion monetaria','Caja','cooperativa',
              N'["CAJERO"]','caja:aprobar-monetaria');
COMMIT;
