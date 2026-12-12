/* D10 · SeguridadDB · Reversión administrativa de D1 o D2 (CooperativaDB). NO es una migración.
   CooperativaDB no puede consultar SeguridadDB: la reversión no ve las solicitudes E0-08. Este
   script cierra esa brecha con un procedimiento de tres pasos, cada uno en una ejecución:

   1. CONGELAR: pone en 'I' PAR-EDITAR y PAR-CANCELAR en Seguridad.TransaccionesInterfaz. El
      servicio E0-08 lee esa fila con UPDLOCK, HOLDLOCK al solicitar y al aprobar: las
      solicitudes que se estén creando terminan antes y, desde el COMMIT, nadie puede crear ni
      aprobar cambios de parámetros (503 OPERACION_NO_CONFIGURADA). Sí se puede rechazar,
      cancelar y recuperar lo ya aprobado. Afecta a todos los parámetros: use una ventana de
      mantenimiento avisada.
   2. CONSTANCIA (solo lectura): exige que siga congelado y que no haya solicitudes en curso
      (Pendiente o Aprobada, incluidas las de recuperación) sobre las seis banderas. Devuelve la
      constancia que el down de D1 o D2 exige en SESSION_CONTEXT(N'd10_constancia_seguridad');
      vale 60 minutos.
   3. DESCONGELAR: vuelve a 'A' las operaciones congeladas, después del down.

   Límite: la constancia es una prueba de procedimiento, no una consulta entre bases; el down
   solo comprueba su forma y su antigüedad. Mantener el congelamiento entre CONSTANCIA y el
   down es lo que impide la carrera. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
/* ===== COMPLETAR ===== */
DECLARE @BaseDestino sysname = N'';      -- nombre exacto de la base
DECLARE @Accion varchar(12) = '';        -- CONGELAR, CONSTANCIA o DESCONGELAR
DECLARE @Confirmar bit = 0;              -- 0 = ensayo (revierte); 1 = guarda
/* ===== FIN ===== */

IF @BaseDestino <> DB_NAME() THROW 57244, N'Confirme la base destino.', 1;
IF ISNULL(@Accion, '') NOT IN ('CONGELAR', 'CONSTANCIA', 'DESCONGELAR') THROW 57244, N'Indique la acción.', 1;

-- Solicitudes en curso sobre las seis banderas (Pendiente, o Aprobada sin terminar).
DECLARE @EnCurso int;

BEGIN TRANSACTION;
IF @Accion = 'CONGELAR'
BEGIN
    IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
                   WHERE CodigoTransaccion = 'PAR-EDITAR' AND Estado = 'A')
        THROW 57244, N'PAR-EDITAR no está activa: ya está congelada o falta en el catálogo.', 1;
    UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'I'
    WHERE CodigoTransaccion IN ('PAR-EDITAR', 'PAR-CANCELAR') AND Estado = 'A';
END
ELSE IF @Accion = 'DESCONGELAR'
BEGIN
    UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'A'
    WHERE CodigoTransaccion IN ('PAR-EDITAR', 'PAR-CANCELAR') AND Estado = 'I';
    IF @@ROWCOUNT = 0 THROW 57244, N'No hay operaciones congeladas.', 1;
END
ELSE
BEGIN
    IF EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (HOLDLOCK)
               WHERE CodigoTransaccion IN ('PAR-EDITAR', 'PAR-CANCELAR') AND Estado = 'A')
       OR NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion = 'PAR-EDITAR')
        THROW 57244, N'Congele primero PAR-EDITAR y PAR-CANCELAR (CONGELAR).', 1;
END;

SELECT IdSolicitud, CodigoTransaccion, IdObjetivo, IdAgencia, Estado, FechaSolicitud, Intentos, CodigoError
FROM Seguridad.SolicitudAprobacion WITH (HOLDLOCK)
WHERE EnCurso = 1
  AND CodigoTransaccion IN ('PAR-EDITAR', 'PAR-CANCELAR')
  AND IdObjetivo IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_PAGO_REDENCION',
                     'FUNCION_CAJA_RETIRO', 'FUNCION_TRANSACCION_REVERSO', 'FUNCION_CAJA_TRANSFERENCIA')
ORDER BY FechaSolicitud;
SET @EnCurso = @@ROWCOUNT;

IF @Accion = 'CONSTANCIA'
BEGIN
    IF @EnCurso > 0
        THROW 57244, N'Hay solicitudes en curso sobre las banderas: recházelas, cancélelas o termínelas antes de revertir.', 1;
    -- Hora UTC truncada al segundo (sin redondear hacia el futuro).
    SELECT N'D10|' + CONVERT(char(19), SYSUTCDATETIME(), 126) + N'|'
           + CONVERT(nvarchar(20), ISNULL((SELECT MAX(IdSolicitud) FROM Seguridad.SolicitudAprobacion), 0))
           AS Constancia;
    ROLLBACK;
    PRINT N'LISTO: use la constancia en el down de D1 o D2 dentro de 60 minutos, sin descongelar antes.';
    RETURN;
END;

IF @Confirmar = 1 BEGIN COMMIT; PRINT N'GUARDADO: ' + @Accion + N'.'; END
ELSE BEGIN ROLLBACK; PRINT N'ENSAYO: no se guardó nada. Use @Confirmar = 1.'; END;
