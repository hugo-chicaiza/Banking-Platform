/* E7 y E0-08 · Verificacion de SeguridadDB (solo lectura).
   Ejecutar en SSMS sobre SeguridadDB del servidor a verificar.
   Solo SELECT: no crea, modifica, resuelve ni borra nada. No cambia el estado de ninguna
   solicitud: las acciones que sugiere se hacen por la API, con su autorizacion.

   Los permisos y roles efectivos viven en WorkOS: aqui solo se comprueba lo que SQL
   declara (catalogo de operaciones de aprobacion). Asignar permisos en WorkOS es aparte.

   Resultados:
     1 Objetos de E0-08 instalados
     2 Catalogo de operaciones de aprobacion que usa E7 (roles y permiso esperados)
     3 Tipos de evento de auditoria de E7 y E0-08
     4 Tareas programadas de E0-08 y su ultima ejecucion
     5 Solicitudes Aprobada pendientes de aplicacion, por operacion
     6 Detalle de solicitudes Aprobada (las 200 mas antiguas)
     7 Solicitudes con reintentos acumulados, por estado y codigo
     8 Posibles solicitudes bloqueadas (requieren revision o resolucion administrativa)
     9 Fallidas de los ultimos 30 dias, por operacion y codigo */
SET NOCOUNT ON;
SET TRANSACTION ISOLATION LEVEL READ COMMITTED;

DECLARE @tope int = 10; -- APR_MAX_INTENTOS_RECUPERACION vigente (CooperativaDB, resultado 9 del otro script)

/* 1 · Objetos de E0-08. */
SELECT Objeto, CASE WHEN Presente = 1 THEN 'Presente' ELSE 'Falta' END AS Estado
FROM (VALUES
    ('Seguridad.TransaccionesInterfaz', CASE WHEN OBJECT_ID(N'Seguridad.TransaccionesInterfaz', N'U') IS NOT NULL THEN 1 ELSE 0 END),
    ('Seguridad.SolicitudAprobacion', CASE WHEN OBJECT_ID(N'Seguridad.SolicitudAprobacion', N'U') IS NOT NULL THEN 1 ELSE 0 END),
    ('Seguridad.SolicitudAprobacion.Intentos', CASE WHEN COL_LENGTH(N'Seguridad.SolicitudAprobacion', N'Intentos') IS NOT NULL THEN 1 ELSE 0 END),
    ('Seguridad.SolicitudAprobacionEvento', CASE WHEN OBJECT_ID(N'Seguridad.SolicitudAprobacionEvento', N'U') IS NOT NULL THEN 1 ELSE 0 END),
    ('Seguridad.AprobacionAplicada', CASE WHEN OBJECT_ID(N'Seguridad.AprobacionAplicada', N'U') IS NOT NULL THEN 1 ELSE 0 END),
    ('Auditoria.EventoPendiente', CASE WHEN OBJECT_ID(N'Auditoria.EventoPendiente', N'U') IS NOT NULL THEN 1 ELSE 0 END),
    ('Sistema.Tarea', CASE WHEN OBJECT_ID(N'Sistema.Tarea', N'U') IS NOT NULL THEN 1 ELSE 0 END),
    ('Indice UX_SA_E008_EnCurso', CASE WHEN EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_SA_E008_EnCurso'
                                       AND object_id = OBJECT_ID(N'Seguridad.SolicitudAprobacion')) THEN 1 ELSE 0 END),
    ('Disparador trg_SA_E008_Inmutable', CASE WHEN OBJECT_ID(N'Seguridad.trg_SA_E008_Inmutable', N'TR') IS NOT NULL THEN 1 ELSE 0 END)
) AS o (Objeto, Presente)
ORDER BY Objeto;

/* 2 · Catalogo de operaciones de aprobacion que usa E7. Los roles se comparan como conjunto. */
SELECT e.Historia, e.Codigo,
       CASE
           WHEN t.CodigoTransaccion IS NULL THEN 'Falta'
           WHEN t.Estado <> 'A' THEN 'Inactiva'
           WHEN t.BaseObjetivo <> e.Base THEN 'Base distinta'
           WHEN e.Permiso IS NOT NULL AND t.PermisoAprobacion <> e.Permiso THEN 'Permiso distinto'
           WHEN EXISTS (SELECT value FROM OPENJSON(t.RolesEjecucion)
                        EXCEPT SELECT value FROM OPENJSON(e.Roles))
             OR EXISTS (SELECT value FROM OPENJSON(e.Roles)
                        EXCEPT SELECT value FROM OPENJSON(t.RolesEjecucion)) THEN 'Roles distintos'
           ELSE 'Correcta'
       END AS Estado,
       t.BaseObjetivo, t.RolesEjecucion, t.PermisoAprobacion
FROM (VALUES
    ('E7-06/E7-10/E7-11', 'CAJA-MONETARIA', 'cooperativa', N'["CAJERO"]', 'caja:aprobar-monetaria'),
    ('E7-08', 'TRX-REVERSAR', 'cooperativa', N'["CAJERO","SUPERVISOR"]', 'trx-aprobar-reverso'),
    ('E6-09/E7-10', 'CTA-LIQUIDAR-APORTES', 'cooperativa', N'["ADMIN","ASESOR"]', 'cuentas:aprobar'),
    ('E0-09/CAJ', 'PAR-EDITAR', 'cooperativa', N'["ADMIN"]', 'parametros:aprobar'),
    ('E4-04', 'CON-ASIENTO-MANUAL', 'cooperativa', N'["CONTADOR","ADMIN","SUPERVISOR"]', 'con-plantilla-aprobar'),
    -- E1-04 (fuera de E7): la cola de roles es opcional. 'Falta' significa que no se aplico
    -- 202611240900_e104_roles_aprobacion (requiere E104_PERMISO_APROBAR_ROLES); no bloquea E7.
    ('E1-04 opcional', 'SEG-USUARIO-ROLES', 'seguridad', N'["ADMIN"]', NULL)
) AS e (Historia, Codigo, Base, Roles, Permiso)
LEFT JOIN Seguridad.TransaccionesInterfaz AS t ON t.CodigoTransaccion = e.Codigo
ORDER BY e.Historia, e.Codigo;

/* 3 · Tipos de evento de auditoria (catalogo Auditoria.TipoEvento). */
SELECT e.Historia, e.CodigoEvento,
       CASE WHEN t.CodigoEvento IS NULL THEN 'Falta'
            WHEN t.Estado <> 'A' THEN 'Inactivo' ELSE 'Activo' END AS Estado,
       t.EnTransaccion
FROM (VALUES
    ('E0-08', 'APR_SOLICITUD_CREADA'), ('E0-08', 'APR_SOLICITUD_RESUELTA'),
    ('E0-08', 'APR_SOLICITUD_CANCELADA'), ('E0-08', 'APR_AUTOAPROBACION_INTENTO'),
    ('E0-08', 'APR_OPERACION_EJECUTADA'),
    ('E7-01', 'REGISTRAR_DEPOSITO'), ('E7-02', 'REGISTRAR_RETIRO'), ('E7-01', 'TRX_OPERACION'),
    ('E7-01', 'TRX_RECHAZADA'),
    ('E7-05', 'TRX_COMISION_COBRADA'), ('E7-05', 'TRX_COMISION_EXONERADA'),
    ('E7-07', 'TRX_COMPROBANTE_IMPRESO'), ('E7-07', 'TRX_COMPROBANTE_REIMPRESO'),
    ('E7-08', 'REVERSAR_TRANSACCION'), ('E7-08', 'TRX_REVERSO_SOLICITADO'), ('E7-08', 'TRX_REVERSO_APLICADO'),
    ('E7-10', 'CAJ_APORTE'), ('E7-10', 'CAJ_PAGO_REDENCION'),
    ('E7-11', 'CAJ_TRANSFERENCIA'),
    ('E6-09', 'APO_LIQUIDACION'), ('E6-09', 'APO_REDENCION_PAGADA'), ('E6-09', 'APO_APORTE_RECHAZADO_TOPE'),
    ('CAJ', 'CAJ_LIMITE_EFECTIVO_ACTUALIZADO')
) AS e (Historia, CodigoEvento)
LEFT JOIN Auditoria.TipoEvento AS t ON t.CodigoEvento = e.CodigoEvento
ORDER BY e.Historia, e.CodigoEvento;

/* 4 · Tareas de E0-08 y su ultima ejecucion. Parcial con TAREA_PARCIAL senala solicitudes
   que siguen sin aplicarse (por ejemplo, con los reintentos agotados). */
SELECT t.Codigo, t.Estado, t.PermiteManual, u.InicioUTC, u.FinUTC, u.Resultado,
       u.Procesados, u.Modificados, u.CodigoError
FROM Sistema.Tarea AS t
OUTER APPLY (SELECT TOP (1) * FROM Sistema.TareaEjecucion AS x
             WHERE x.Codigo = t.Codigo ORDER BY x.IdEjecucion DESC) AS u
WHERE t.Codigo IN ('APR_RECUPERACION', 'APR_AUD_RELEVO', 'APR_RESUMEN_ANTIGUAS')
ORDER BY t.Codigo;

/* 5 · Aprobada pendientes de aplicacion, por operacion. */
SELECT IdOrganizacion, CodigoTransaccion, COUNT(*) AS Solicitudes,
       MIN(FechaResolucion) AS AprobadaDesde, MAX(Intentos) AS MaxIntentos,
       SUM(CASE WHEN Intentos >= @tope THEN 1 ELSE 0 END) AS ConReintentosAgotados
FROM Seguridad.SolicitudAprobacion
WHERE Estado = 'Aprobada'
GROUP BY IdOrganizacion, CodigoTransaccion
ORDER BY IdOrganizacion, CodigoTransaccion;

/* 6 · Detalle de las Aprobada mas antiguas. Cruzar IdSolicitud con el resultado 10 del
   script de CooperativaDB: si hay comprobante, la operacion ya se aplico. */
SELECT TOP (200) IdSolicitud, IdOrganizacion, CodigoTransaccion, TipoObjetivo, IdObjetivo,
       IdAgencia, FechaResolucion, DATEDIFF(minute, FechaResolucion, SYSUTCDATETIME()) AS MinutosAprobada,
       Intentos, CodigoError
FROM Seguridad.SolicitudAprobacion
WHERE Estado = 'Aprobada'
ORDER BY FechaResolucion, IdSolicitud;

/* 7 · Reintentos acumulados, por estado y codigo. */
SELECT Estado, CodigoTransaccion, CodigoError, COUNT(*) AS Solicitudes,
       MIN(Intentos) AS MinIntentos, MAX(Intentos) AS MaxIntentos
FROM Seguridad.SolicitudAprobacion
WHERE Intentos > 0
GROUP BY Estado, CodigoTransaccion, CodigoError
ORDER BY Estado, CodigoTransaccion, CodigoError;

/* 8 · Posibles solicitudes bloqueadas. Siguen Aprobada (EnCurso=1, impiden otra solicitud
   del mismo objetivo) y:
   - tienen el codigo generico anterior (APROBACION_PENDIENTE_RECUPERACION), con el que el
     backend previo tambien dejaba los rechazos definitivos de las operaciones diferidas; o
   - agotaron el tope de reintentos; o
   - llevan mas de un dia aprobadas.
   No resolver aqui: verificar el comprobante (CooperativaDB, resultado 10) y usar
   POST /aprobaciones/{id}/cerrar-fallida cuando la correccion de E0-08 este desplegada. */
SELECT IdSolicitud, IdOrganizacion, CodigoTransaccion, TipoObjetivo, IdObjetivo, IdAgencia,
       FechaResolucion, Intentos, CodigoError,
       CASE
           WHEN CodigoError = 'APROBACION_PENDIENTE_RECUPERACION' THEN 'Codigo generico anterior'
           WHEN Intentos >= @tope THEN 'Reintentos agotados'
           ELSE 'Aprobada hace mas de un dia'
       END AS Motivo
FROM Seguridad.SolicitudAprobacion
WHERE Estado = 'Aprobada'
  AND (CodigoError = 'APROBACION_PENDIENTE_RECUPERACION'
       OR Intentos >= @tope
       OR FechaResolucion < DATEADD(day, -1, SYSUTCDATETIME()))
ORDER BY FechaResolucion, IdSolicitud;

/* 9 · Fallidas de los ultimos 30 dias. */
SELECT CodigoTransaccion, CodigoError, COUNT(*) AS Solicitudes, MAX(FechaResolucion) AS Ultima
FROM Seguridad.SolicitudAprobacion
WHERE Estado = 'Fallida' AND FechaResolucion >= DATEADD(day, -30, SYSUTCDATETIME())
GROUP BY CodigoTransaccion, CodigoError
ORDER BY CodigoTransaccion, CodigoError;
