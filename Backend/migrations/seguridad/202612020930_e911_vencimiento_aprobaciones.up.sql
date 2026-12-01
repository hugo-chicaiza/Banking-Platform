SET XACT_ABORT ON;
IF DB_NAME() <> N'SeguridadDB'
   OR COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57668,'Confirme SeguridadDB para E9-11.',1;
IF OBJECT_ID(N'Sistema.Tarea',N'U') IS NULL OR OBJECT_ID(N'Auditoria.TipoEvento',N'U') IS NULL
    THROW 57668,'Falta el catalogo de tareas o de auditoria.',1;
BEGIN TRANSACTION;
IF NOT EXISTS (SELECT 1 FROM Sistema.Tarea WITH(UPDLOCK,HOLDLOCK) WHERE Codigo='CRE_VENCER_APROBACIONES')
    INSERT Sistema.Tarea(Codigo,Descripcion,Modulo,Programacion,PermiteManual,VentanaEsperadaMin,Estado)
    VALUES('CRE_VENCER_APROBACIONES',N'Vence aprobaciones de credito no desembolsadas',
           'Creditos',N'Diaria con fecha de Ecuador',1,1440,'I');
INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT v.Codigo,v.Modulo,v.Severidad,1
FROM (VALUES ('CRE_APROBACION_VENCIDA', 'creditos', 'Sensible')) v(Codigo,Modulo,Severidad)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK) WHERE CodigoEvento=v.Codigo
);
IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WHERE CodigoEvento='CRE_APROBACION_VENCIDA'
      AND Modulo='creditos' AND Severidad='Sensible' AND EnTransaccion=1 AND Estado='A'
)
    THROW 57668,'Evento de vencimiento incompatible.',1;
COMMIT TRANSACTION;
SELECT Codigo,Estado,PermiteManual FROM Sistema.Tarea WHERE Codigo='CRE_VENCER_APROBACIONES';
SELECT CodigoEvento,Estado,EnTransaccion FROM Auditoria.TipoEvento WHERE CodigoEvento='CRE_APROBACION_VENCIDA';
