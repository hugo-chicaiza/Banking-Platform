/* D10 · SeguridadDB · Solo lectura. Ejecutar en SSMS antes de revertir D10 (down de
   202612121400 o 202612121410 en CooperativaDB) o de retirar PAR-CANCELAR (down de
   202612121420 en SeguridadDB).

   CooperativaDB no puede ver SeguridadDB: las reversiones de CooperativaDB se detienen
   ante valores ya aprobados, pero no ven las solicitudes en curso. Esas solicitudes no
   llegan a aplicarse (la versión del objetivo cambia y quedan Fallida), aunque conviene
   resolverlas antes. Resultado esperado: 1) sin filas; 2) solo para la reversión de
   PAR-CANCELAR, cero. No modifica datos. */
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
