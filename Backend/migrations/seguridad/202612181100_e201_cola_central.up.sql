SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57610,'Confirme la base de seguridad.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 IF OBJECT_ID(N'Seguridad.TransaccionesInterfaz',N'U') IS NULL
    OR OBJECT_ID(N'Auditoria.TipoEvento',N'U') IS NULL
    THROW 57610,'Faltan los catalogos de aprobaciones o auditoria.',1;
 IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK,HOLDLOCK)
                WHERE CodigoTransaccion='CON-CORTE-E201')
    INSERT Seguridad.TransaccionesInterfaz
      (CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion,EsSensible,Estado)
    VALUES ('CON-CORTE-E201',N'Corte contable E2-01','Contabilidad','cooperativa',N'["CONTADOR"]','con-reclasificacion-aprobar',1,'A');
 IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='CON-CORTE-E201'
    AND BaseObjetivo='cooperativa' AND RolesEjecucion=N'["CONTADOR"]'
    AND PermisoAprobacion='con-reclasificacion-aprobar' AND EsSensible=1)
    THROW 57610,'La configuracion de CON-CORTE-E201 es incompatible.',1;
 UPDATE Seguridad.TransaccionesInterfaz SET Estado='A'
 WHERE CodigoTransaccion='CON-CORTE-E201' AND Estado='I';
 COMMIT;
END TRY
BEGIN CATCH
 IF XACT_STATE()<>0 ROLLBACK;
 THROW;
END CATCH;
