SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57986,'Confirme SeguridadDB para la tarea E9-13.',1;
IF OBJECT_ID(N'Sistema.Tarea',N'U') IS NULL OR OBJECT_ID(N'Auditoria.TipoEvento',N'U') IS NULL
    THROW 57986,'Falta el catalogo de tareas.',1;
BEGIN TRANSACTION;
INSERT Sistema.Tarea(Codigo,Descripcion,Modulo,Programacion,PermiteManual,VentanaEsperadaMin,Estado)
SELECT v.Codigo,v.Descripcion,'Creditos',N'En el cierre diario o por el ejecutor de recuperacion',0,1440,'I'
FROM (VALUES ('CRE_DEVENGO',N'Recupera el devengo ordinario de creditos por fecha contable'))
     v(Codigo,Descripcion)
WHERE NOT EXISTS(SELECT 1 FROM Sistema.Tarea WITH(UPDLOCK,HOLDLOCK) WHERE Codigo='CRE_DEVENGO');
INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT 'CRE_ESTADO_CARTERA','creditos','Sensible',1
WHERE NOT EXISTS(SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK) WHERE CodigoEvento='CRE_ESTADO_CARTERA');
COMMIT TRANSACTION;
