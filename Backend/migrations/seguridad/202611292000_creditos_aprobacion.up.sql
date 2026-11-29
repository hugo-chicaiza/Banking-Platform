SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57531, 'Falta confirmar la base destino de E9-01.', 1;
BEGIN TRANSACTION;
INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion,EsSensible,Estado)
VALUES
    ('CRE-CONFIGURACION',N'Programar configuración de crédito','Creditos','cooperativa',N'["ADMIN"]','productos:aprobar',1,'A');
INSERT Auditoria.TipoEvento (CodigoEvento,Modulo,Severidad,EnTransaccion)
VALUES ('CRE_CONFIGURACION_PROGRAMADA','creditos','Sensible',1);
COMMIT TRANSACTION;
