/* SeguridadDB · solo lectura. Operación y evento de E7-16, y solicitudes recientes. */
SET NOCOUNT ON;
SELECT CodigoTransaccion, BaseObjetivo, RolesEjecucion, PermisoAprobacion, EsSensible, Estado,
       CASE WHEN BaseObjetivo='cooperativa' AND RolesEjecucion=N'["CUMPLIMIENTO"]'
                 AND PermisoAprobacion='ret-ejecutar:aprobar' AND EsSensible=1 AND Estado='A'
            THEN 'OK' ELSE 'REVISAR' END AS Resultado
FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion IN ('RET-EJECUTAR','CTA-LIBERACION');
SELECT CodigoEvento, Modulo, Severidad, EnTransaccion
FROM Auditoria.TipoEvento WHERE CodigoEvento='CTA_RETENCION_EJECUTADA';
SELECT TOP (20) * FROM Seguridad.SolicitudAprobacion
WHERE CodigoTransaccion='RET-EJECUTAR' ORDER BY 1 DESC;
