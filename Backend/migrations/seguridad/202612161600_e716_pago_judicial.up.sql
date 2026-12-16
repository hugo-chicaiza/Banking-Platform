/* E7-16 · Pago por orden judicial (operación E0-08 RET-EJECUTAR) y su evento de auditoría.
   Debe coincidir con app/modules/cuentas/pago_retencion.OPERACION: la API responde 503
   OPERACION_NO_CONFIGURADA si la base, el permiso de aprobación o los roles difieren.
   Los permisos ret-ejecutar y ret-ejecutar:aprobar se asignan en WorkOS, no aquí.
   Repetible: una fila compatible se conserva; una distinta detiene todo. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57716,N'Falta confirmar la base destino de E7-16.',1;
BEGIN TRANSACTION;
INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion,EsSensible,Estado)
SELECT 'RET-EJECUTAR',N'Pagar retención por orden judicial','Cuentas','cooperativa',
       N'["CUMPLIMIENTO"]','ret-ejecutar:aprobar',1,'A'
WHERE NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH(UPDLOCK,HOLDLOCK)
                  WHERE CodigoTransaccion='RET-EJECUTAR');
IF EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz
    WHERE CodigoTransaccion='RET-EJECUTAR'
      AND (BaseObjetivo<>'cooperativa' OR RolesEjecucion<>N'["CUMPLIMIENTO"]'
           OR PermisoAprobacion<>'ret-ejecutar:aprobar' OR EsSensible<>1 OR Estado<>'A')
)
    THROW 57716,N'La configuración existente de RET-EJECUTAR es incompatible.',1;
INSERT Auditoria.TipoEvento (CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT 'CTA_RETENCION_EJECUTADA','cuentas','Sensible',1
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK)
                  WHERE CodigoEvento='CTA_RETENCION_EJECUTADA');
IF EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WHERE CodigoEvento='CTA_RETENCION_EJECUTADA'
      AND (Modulo<>'cuentas' OR Severidad<>'Sensible' OR EnTransaccion<>1)
)
    THROW 57716,N'El evento CTA_RETENCION_EJECUTADA existente es incompatible.',1;
COMMIT;
