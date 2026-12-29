-- multientidad: por-entidad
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
    THROW 58070, N'Confirme SeguridadDB como destino.', 1;
BEGIN TRANSACTION;
DECLARE @entidad smallint=CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'));
IF @entidad IS NULL OR @entidad<1 THROW 58072, N'Falta la entidad de la migración.', 1;

IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH(UPDLOCK,HOLDLOCK)
               WHERE CodigoTransaccion='SEG-EXPORTAR')
    INSERT Seguridad.TransaccionesInterfaz
        (CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion,EsSensible,Estado)
    VALUES ('SEG-EXPORTAR',N'Autorizar exportación masiva','Seguridad','seguridad',
            N'["ADMIN","ASESOR","CAJERO","SUPERVISOR","APROBADOR_CREDITO","CONTADOR","AUDITOR","CUMPLIMIENTO"]',
            N'seg-exportar-aprobar',1,'A');

UPDATE Seguridad.TransaccionesInterfaz SET Estado='A'
WHERE CodigoTransaccion='SEG-EXPORTAR' AND Estado='I' AND PermisoAprobacion='seg-exportar-aprobar' AND EsSensible=1;
INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT e.codigo,e.modulo,e.severidad,e.cola
FROM (VALUES ('SEG_EXPORT_ENTREGA','seguridad','Sensible',0),
             ('SEG_EXPORT_APROBADA','seguridad','Seguridad',1),
             ('SEG_EXPORT_RECHAZADA','seguridad','Seguridad',1)) e(codigo,modulo,severidad,cola)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK) WHERE CodigoEvento=e.codigo);

INSERT Auditoria.ReglaAlerta
    (IdEntidad,Codigo,Nombre,Descripcion,CodigoEvento,FiltroResultado,FiltroTexto,CantidadMinima,VentanaMinutos,AgruparPor,Estado)
SELECT @entidad,e.codigo,e.nombre,N'Verificar volumen y solicitante en E0-08.',e.codigo,NULL,NULL,1,60,'Usuario','A'
FROM (VALUES ('SEG_EXPORT_APROBADA',N'Exportación masiva aprobada'),
             ('SEG_EXPORT_RECHAZADA',N'Exportación masiva rechazada')) e(codigo,nombre)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.ReglaAlerta WITH(UPDLOCK,HOLDLOCK) WHERE IdEntidad=@entidad AND Codigo=e.codigo);
UPDATE Auditoria.ReglaAlerta SET Estado='A'
WHERE IdEntidad=@entidad AND Codigo IN ('SEG_EXPORT_APROBADA','SEG_EXPORT_RECHAZADA') AND Estado='I';
COMMIT TRANSACTION;
