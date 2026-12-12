/* D10 · SeguridadDB · Solo lectura. Ejecutar en SSMS antes de revertir D10 (down de
   202612121400 o 202612121410 en CooperativaDB) o de retirar PAR-CANCELAR (down de
   202612121420 en SeguridadDB).

   CooperativaDB no puede ver SeguridadDB: las reversiones de D1 y D2 exigen la constancia
   de scripts/sql/d10/reversion_congelar_seguridad.sql, que congela PAR-EDITAR y
   PAR-CANCELAR y solo se emite sin solicitudes en curso. Esta consulta sirve para
   preparar esa ventana y para comprobar después del down. También sirve después de
   aplicar 202612121420. No modifica datos. Resultados esperados:
   1) sin filas;
   2) solo para la reversión de PAR-CANCELAR, cero;
   3) PAR-CANCELAR en LISTO y PAR-EDITAR activa (CONGELADA solo durante una reversión);
   4) PAR_VALOR_CANCELADO y PAR_VALOR_REGISTRADO en LISTO;
   5) conservación: solicitudes PAR-EDITAR y PAR-CANCELAR por estado; comparar antes y
      después de cada migración o reversión (ninguna borra solicitudes). */
SET NOCOUNT ON;

-- 1. Solicitudes Pendiente o Aprobada (incluidas las que están en recuperación).
SELECT IdSolicitud, CodigoTransaccion, IdObjetivo, IdAgencia, Estado, FechaSolicitud,
       Intentos, CodigoError
FROM Seguridad.SolicitudAprobacion
WHERE EnCurso = 1
  AND CodigoTransaccion IN ('PAR-EDITAR', 'PAR-CANCELAR')
  AND IdObjetivo IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_DEPOSITO',
                     'FUNCION_CAJA_PAGO_REDENCION', 'FUNCION_CAJA_RETIRO',
                     'FUNCION_TRANSACCION_REVERSO', 'FUNCION_CAJA_TRANSFERENCIA')
ORDER BY FechaSolicitud;

-- 2. Uso de PAR-CANCELAR en cualquier estado (su reversión se detiene si es mayor que cero).
SELECT COUNT(*) AS SolicitudesParCancelar
FROM Seguridad.SolicitudAprobacion
WHERE CodigoTransaccion = 'PAR-CANCELAR';

-- 3. Configuración de las operaciones de parámetros en el catálogo E0-08.
SELECT o.Codigo, t.NombreTransaccion, t.Modulo, t.BaseObjetivo, t.RolesEjecucion,
       t.PermisoAprobacion, t.EsSensible, t.Estado,
       CASE WHEN t.CodigoTransaccion IS NULL THEN 'FALTA'
            WHEN t.Estado = 'I' THEN 'CONGELADA'
            WHEN o.Codigo = 'PAR-CANCELAR'
                 AND NOT (t.NombreTransaccion = N'Cancelar valores programados de parametros'
                          AND t.Modulo = 'Parametros' AND t.BaseObjetivo = 'cooperativa'
                          AND t.RolesEjecucion = N'["ADMIN"]' AND t.PermisoAprobacion = 'parametros:aprobar'
                          AND t.EsSensible = 1) THEN 'REVISAR'
            ELSE 'LISTO' END AS Estado_D10
FROM (VALUES ('PAR-EDITAR'), ('PAR-CANCELAR')) o (Codigo)
LEFT JOIN Seguridad.TransaccionesInterfaz t ON t.CodigoTransaccion = o.Codigo
ORDER BY o.Codigo;

-- 4. Eventos de auditoría que usa D10.
SELECT e.Codigo, t.Modulo, t.Estado,
       CASE WHEN t.CodigoEvento IS NULL THEN 'FALTA'
            WHEN t.Modulo = 'parametros' AND t.Estado = 'A' THEN 'LISTO'
            ELSE 'REVISAR' END AS Estado_D10
FROM (VALUES ('PAR_VALOR_CANCELADO'), ('PAR_VALOR_REGISTRADO')) e (Codigo)
LEFT JOIN Auditoria.TipoEvento t ON t.CodigoEvento = e.Codigo
ORDER BY e.Codigo;

-- 5. Conservación de solicitudes (ninguna migración ni reversión de D10 las borra).
SELECT CodigoTransaccion, Estado, COUNT(*) AS Solicitudes, MIN(IdSolicitud) AS PrimeraId,
       MAX(IdSolicitud) AS UltimaId
FROM Seguridad.SolicitudAprobacion
WHERE CodigoTransaccion IN ('PAR-EDITAR', 'PAR-CANCELAR')
GROUP BY CodigoTransaccion, Estado
ORDER BY CodigoTransaccion, Estado;
