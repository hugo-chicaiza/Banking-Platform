SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 58240,N'Confirme la base destino interbancaria.',1;
BEGIN TRANSACTION;
IF NOT EXISTS(SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH(UPDLOCK,HOLDLOCK) WHERE CodigoTransaccion='TIB-LOTE')
    INSERT Seguridad.TransaccionesInterfaz
        (CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion)
    VALUES ('TIB-LOTE',N'Aprobar lote interbancario recibido','Interbancarias','cooperativa',
            N'["CONTADOR","SUPERVISOR"]','tib-recibidas:aprobar');
ELSE IF EXISTS(SELECT 1 FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='TIB-LOTE'
        AND (Modulo<>'Interbancarias' OR BaseObjetivo<>'cooperativa' OR EsSensible<>1
             OR RolesEjecucion<>N'["CONTADOR","SUPERVISOR"]' OR PermisoAprobacion<>'tib-recibidas:aprobar'))
    THROW 58244,N'Operación interbancaria incompatible.',1;
COMMIT TRANSACTION;
