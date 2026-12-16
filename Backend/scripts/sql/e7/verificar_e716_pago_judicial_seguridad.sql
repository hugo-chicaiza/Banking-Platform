/* SeguridadDB · solo lectura. Operación y evento de E7-16, y solicitudes recientes. */
SET NOCOUNT ON;
-- Cada operación se compara con su propia configuración: RET-EJECUTAR (E7-16) y
-- CTA-LIBERACION (E6-05, migración 202611241400_cuentas_retenciones).
SELECT e.Codigo AS CodigoTransaccion, t.BaseObjetivo, t.RolesEjecucion, t.PermisoAprobacion,
       t.EsSensible, t.Estado,
       CASE WHEN t.CodigoTransaccion IS NULL THEN 'FALTA'
            WHEN t.BaseObjetivo='cooperativa' AND t.RolesEjecucion=e.Roles
                 AND t.PermisoAprobacion=e.Permiso AND t.EsSensible=1 AND t.Estado='A'
            THEN 'OK' ELSE 'REVISAR' END AS Resultado
FROM (VALUES ('RET-EJECUTAR',N'["CUMPLIMIENTO"]','ret-ejecutar:aprobar'),
             ('CTA-LIBERACION',N'["ADMIN","SUPERVISOR","CUMPLIMIENTO"]','cta-retencion'))
     e(Codigo,Roles,Permiso)
LEFT JOIN Seguridad.TransaccionesInterfaz t ON t.CodigoTransaccion=e.Codigo;
SELECT CodigoEvento, Modulo, Severidad, EnTransaccion
FROM Auditoria.TipoEvento WHERE CodigoEvento='CTA_RETENCION_EJECUTADA';
SELECT TOP (20) * FROM Seguridad.SolicitudAprobacion
WHERE CodigoTransaccion='RET-EJECUTAR' ORDER BY 1 DESC;
