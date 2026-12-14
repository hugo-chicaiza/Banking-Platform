/* Solo lectura. Referencias SQL, sin acreditar concesiones efectivas en WorkOS. */
SET NOCOUNT ON;
SELECT CASE WHEN OBJECT_ID(N'Seguridad.InterbancariaCorrelacion',N'U') IS NULL THEN 'FALTA' ELSE 'PRESENTE' END AS Correlacion;
SELECT CodigoTransaccion,RolesEjecucion,PermisoAprobacion,EsSensible,Estado
FROM Seguridad.TransaccionesInterfaz WHERE Modulo='Interbancarias' ORDER BY CodigoTransaccion;
SELECT CASE WHEN EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz
    WHERE Modulo='Interbancarias' AND Estado='A' AND EsSensible=1)
    THEN 'REVISAR_ROLES_Y_PERMISOS' ELSE 'OPERACIONES_PENDIENTES' END AS Resultado;
SELECT v.CodigoEvento, e.Estado,
       CASE WHEN e.CodigoEvento IS NULL THEN 'PENDIENTE' ELSE 'REVISAR_ESTADO' END AS Resultado
FROM (VALUES ('TIB_ORDEN_CREADA'),('TIB_ORDEN_ESTADO'),('TIB_LOTE_GENERADO'),
             ('TIB_LOTE_RECIBIDO'),('TIB_RECIBIDA_ASIGNADA'),('TIB_RECIBIDA_DEVUELTA')) v(CodigoEvento)
LEFT JOIN Auditoria.TipoEvento e ON e.CodigoEvento=v.CodigoEvento ORDER BY v.CodigoEvento;
SELECT Codigo,Modulo,Programacion,Estado FROM Sistema.Tarea
WHERE Codigo IN ('APR_RECUPERACION','APR_AUD_RELEVO') OR Modulo='Interbancarias' ORDER BY Codigo;
SELECT TOP (50) Codigo,InicioUTC,FinUTC,Resultado,Procesados,Modificados,CodigoError
FROM Sistema.TareaEjecucion
WHERE Codigo IN ('TIB_RECUPERACION','TIB_RESULTADOS','TIB_RECORDATORIO_NO_ENVIADAS','TIB_CONCILIACION',
                 'TIB_CONCILIACION_TRANSITO')
ORDER BY IdEjecucion DESC;
SELECT CASE WHEN EXISTS (SELECT 1 FROM Sistema.Tarea WHERE Modulo='Interbancarias' AND Estado='A')
    THEN 'REVISAR_DISPARO_Y_EJECUCIONES' ELSE 'RECUPERACION_INTERBANCARIA_SIN_PROGRAMAR' END AS Resultado;
SELECT IdSolicitud,IdOrganizacion,CodigoTransaccion,IdObjetivo,IdAgencia,Estado
FROM Seguridad.SolicitudAprobacion
WHERE EnCurso=1 AND CodigoTransaccion IN ('PAR-EDITAR','PAR-CANCELAR')
    AND IdObjetivo IN ('FUNCION_INTERBANCARIA_SALIDA','FUNCION_INTERBANCARIA_RECEPCION',
                       'TIB_HORA_CORTE','TIB_COMISION_DEVUELVE_EN_RECHAZO',
                       'TIB_ARCHIVO_MAX_BYTES','TIB_ARCHIVO_MAX_LINEAS');
SELECT CodigoTransaccion,Estado,COUNT_BIG(*) AS Solicitudes,MAX(Intentos) AS IntentosMaximos
FROM Seguridad.SolicitudAprobacion WHERE CodigoTransaccion IN ('TIB-LOTE','TIB-RESOLUCION')
GROUP BY CodigoTransaccion,Estado;
