SET XACT_ABORT ON;
IF DB_NAME()<>N'SeguridadDB'
   OR COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57700,'Confirme SeguridadDB para CRE_CUOTAS_VENCIDAS.',1;
IF OBJECT_ID(N'Sistema.Tarea',N'U') IS NULL
   OR OBJECT_ID(N'Auditoria.TipoEvento',N'U') IS NULL
    THROW 57700,'Falta el catalogo institucional de tareas o auditoria.',1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Sistema.Tarea WITH(UPDLOCK,HOLDLOCK)
    WHERE Codigo IN ('CRE_CUOTAS_VENCIDAS','CRE_MORA')
      AND (Estado<>'I' OR PermiteManual<>0)
)
    THROW 57701,'Una tarea E9-11 ya existe activa o admite ejecucion manual; revise antes de continuar.',1;

INSERT Sistema.Tarea(
    Codigo,Descripcion,Modulo,Programacion,PermiteManual,VentanaEsperadaMin,Estado
)
SELECT v.Codigo,v.Descripcion,v.Modulo,v.Programacion,
       v.PermiteManual,v.VentanaEsperadaMin,v.Estado
FROM (VALUES
    ('CRE_CUOTAS_VENCIDAS',N'Marca cuotas vencidas y actualiza dias de mora','Creditos',N'Diaria con fecha contable de Ecuador',0,1440,'I'),
    ('CRE_MORA',N'Devenga mora diaria sobre capital vencido por cuota','Creditos',N'Diaria despues de CRE_CUOTAS_VENCIDAS',0,1440,'I')
) v(Codigo,Descripcion,Modulo,Programacion,PermiteManual,VentanaEsperadaMin,Estado)
WHERE NOT EXISTS (
    SELECT 1 FROM Sistema.Tarea WITH(UPDLOCK,HOLDLOCK) WHERE Codigo=v.Codigo
);

INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT 'CRE_CUOTA_VENCIDA','creditos','Sensible',1
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK)
    WHERE CodigoEvento='CRE_CUOTA_VENCIDA'
);

IF EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento
    WHERE CodigoEvento='CRE_CUOTA_VENCIDA'
      AND (Modulo<>'creditos' OR Severidad<>'Sensible' OR EnTransaccion<>1 OR Estado<>'A')
)
    THROW 57703,'El evento CRE_CUOTA_VENCIDA tiene una definicion incompatible.',1;

IF EXISTS (
    SELECT 1 FROM (VALUES ('CRE_CUOTAS_VENCIDAS'),('CRE_MORA')) v(Codigo)
    LEFT JOIN Sistema.Tarea t ON t.Codigo=v.Codigo
    WHERE t.Codigo IS NULL OR t.Estado<>'I' OR t.PermiteManual<>0
)
    THROW 57702,'Las tareas E9-11 deben quedar inactivas y sin ejecucion manual.',1;

COMMIT TRANSACTION;

SELECT Codigo,Estado,PermiteManual,Programacion
FROM Sistema.Tarea WHERE Codigo IN ('CRE_CUOTAS_VENCIDAS','CRE_MORA');
SELECT CodigoEvento,Estado,EnTransaccion
FROM Auditoria.TipoEvento WHERE CodigoEvento='CRE_CUOTA_VENCIDA';
