# E201 · Evidencia transaccional del corte

Este documento conserva la instrumentación del circuito anterior. La auditoría
vigente se describe en [Corte E2-01 con E0-08](COLA_E008.md).

Preparación, aprobación y ejecución exitosa escriben en `Auditoria.EventoPendiente`
de CooperativaDB dentro de sus respectivas transacciones. El relevo E0-08 y el
escritor E8-02 entregan los eventos a SeguridadDB con el mismo `IdEvento`.

El ejecutor SSMS conserva el permiso vigente de `E201_Ejecutor` y la firma
anterior acepta las invocaciones que solo pasan el recibo. El parámetro opcional
`@Correlacion` permite suministrar un Trace ID opaco de hasta 64 caracteres
ASCII alfanuméricos, punto, guion o guion bajo. En una ejecución nueva, si se
omite, SQL genera un UUID. El operador puede recuperar el valor efectivo pasando
una variable `nvarchar(max)` como `@Correlacion OUTPUT`. La evidencia registra
`ORIGINAL_LOGIN()`, el ID del recibo, el ID del corte y el ID del asiento. El
recibo ejecutado conserva su respuesta `YA_EJECUTADA` y el ID del asiento.

## Instalación en SSMS

1. Pausar las operaciones E201 y capturar los resultados de las consultas de
   verificación. Confirmar en SeguridadDB el escritor encadenado E8-02 y
   `202611292200_trazabilidad_contabilidad_caja.up.sql`. En CooperativaDB
   confirmar E201 004 y 006, la bandeja protegida de
   `202611180802_aprobaciones_entrega.up.sql` y las guardas D-17 vigentes.
2. En SeguridadDB, fijar `SESSION_CONTEXT('migration_database')` a
   `SeguridadDB` y aplicar
   `202611292201_e201_auditoria_transaccional.up.sql`.
3. En CooperativaDB aplicar, en ese orden y sin transacción externa,
   `007_auditoria_workos.sql` y `008_auditoria_ejecucion.up.sql`.
   El 008 exige la definición del ejecutor revisada y conserva sus permisos
   con `ALTER PROCEDURE`. Si se reinstala 006, usar la versión de esta entrega.
4. Desplegar el backend con el procedimiento auditado y el relevo actualizado.
   Confirmar los permisos, el catálogo y el estado del asiento 878. En una
   copia descartable, una operación nueva debe dejar tres eventos distintos
   después de la entrega y una sola ejecución por recibo.

## Consultas de verificación

En CooperativaDB, guardar los resultados antes y después con E201 en pausa.

```sql
SELECT DB_NAME() AS BaseActual,
       OBJECT_ID(N'E201.usp_ValidarAprobacionCorte', N'P') AS Validador,
       OBJECT_ID(N'E201.usp_PlanWorkOSAuditado', N'P') AS PlanAuditado,
       OBJECT_ID(N'Auditoria.trg_EP_E008_Contenido', N'TR') AS GuardaBandeja,
       OBJECT_DEFINITION(OBJECT_ID(N'E201.usp_EjecutarCorte', N'P')) AS Ejecutor;

SELECT USER_NAME(p.grantee_principal_id) AS Rol, OBJECT_NAME(p.major_id) AS Objeto,
       p.state_desc AS Permiso
FROM sys.database_permissions p
WHERE p.class = 1 AND p.minor_id = 0 AND p.permission_name = 'EXECUTE'
  AND p.major_id IN (OBJECT_ID(N'E201.usp_EjecutarCorte'),
      OBJECT_ID(N'E201.usp_PlanWorkOS'), OBJECT_ID(N'E201.usp_PlanWorkOSAuditado'))
ORDER BY Rol, Objeto;

SELECT * FROM Contabilidad.AsientoContable WHERE IdAsientoContable = 878;
SELECT * FROM Contabilidad.MovimientosContables
WHERE IdAsientoContable = 878 ORDER BY IdMovimientoContable;
SELECT IdSolicitud, IdPlan, Estado, IdAsientoContable
FROM E201.ReciboReal WHERE IdAsientoContable = 878 ORDER BY IdSolicitud;

SELECT CodigoEvento, Enviado, COUNT_BIG(*) AS Eventos
FROM Auditoria.EventoPendiente
WHERE CodigoEvento IN ('CON_CORTE_PREPARADO','CON_CORTE_APROBADO','CON_CORTE_EJECUTADO')
GROUP BY CodigoEvento, Enviado;
```

En SeguridadDB, comprobar el escritor, la clasificación y la entrega por ID
o por Trace ID conocido.

```sql
SELECT OBJECT_ID(N'Auditoria.usp_RegistrarEvento', N'P') AS Escritor;
SELECT CodigoEvento, Estado, EnTransaccion FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('CON_CORTE_PREPARADO','CON_CORTE_APROBADO','CON_CORTE_EJECUTADO');

DECLARE @TraceId varchar(64) = 'traza-efectiva-del-ensayo';
SELECT IdEvento, CodigoEvento, IdCorrelacion, IdObjetivo, Secuencia, Hash, HashAnterior
FROM Auditoria.vw_Bitacora
WHERE IdCorrelacion COLLATE Latin1_General_100_BIN2 = @TraceId
ORDER BY Secuencia;
```

## Rollback

1. Pausar los productores E201 y dejar que el relevo entregue todos los eventos
   E201 pendientes. Si SeguridadDB sigue indisponible, conservar la bandeja y
   aplazar el rollback del catálogo hasta completar la entrega.
2. En CooperativaDB ejecutar `008_auditoria_ejecucion.down.sql` y luego
   `007_auditoria_workos.down.sql`. El primero retira la instrumentación del
   ejecutor; el segundo restablece el permiso anterior del servicio WorkOS.
3. Restaurar el backend anterior y aplicar
   `202611292201_e201_auditoria_transaccional.down.sql` en SeguridadDB con el
   contexto de sesión correspondiente. Este script restaura la clasificación
   anterior y conserva la definición de ejecución si ya existe evidencia
   entregada. Repetir las consultas y comprobar el asiento 878 y su recibo.
