# E9-11 — vencimiento de aprobaciones

La tarea CRE_VENCER_APROBACIONES usa el parámetro global vigente CRE_VIGENCIA_APROBACION. Se verificó un valor de 30 días en CooperativaDB. Mantiene la aprobación durante el día en que cumple los 30 días y vence desde el día siguiente. Usa InicioVigenciaAprobacion de E9-06 cuando existe y FechaResolucion para expedientes legados. Sin una fecha disponible, el expediente requiere revisión y la tarea lo conserva.

La tarea bloquea y procesa lotes de 200 solicitudes. Persiste estado, historial y evento CRE_APROBACION_VENCIDA en la misma transacción. Una segunda ejecución omite solicitudes ya vencidas. El desembolso de E9-08 deberá comprobar la vigencia y el estado bajo el mismo bloqueo, incluida una aprobación vencida que el programador aún no haya procesado.

## Migración y activación

En SSMS, abrir SeguridadDB. Verificar DB_NAME() y OBJECT_ID de Sistema.Tarea y Auditoria.TipoEvento. Establecer el contexto en esa conexión:

```sql
EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'SeguridadDB';
```

Ejecutar [el script completo](../migrations/seguridad/202612020930_e911_vencimiento_aprobaciones.up.sql). Debe devolver CRE_VENCER_APROBACIONES/I/1 en alta inicial y CRE_APROBACION_VENCIDA/A/1. El script conserva el estado de la tarea si ya existe. El despliegue del código no inicia el proceso. Activar mediante el catálogo institucional y programarlo solo después del ensayo QA.

En el entorno aislado autorizado, con el catálogo activo, ejecutar desde Backend:

```sh
python -m app.core.tareas ejecutar CRE_VENCER_APROBACIONES --por operador-qa --motivo "Ensayo de vencimiento"
```

Probar una solicitud al límite y otra vencida, una desembolsada y una sin fecha. Repetir la tarea, cotejar historial y Trace ID con el relay y probar concurrencia con el futuro E9-08. Para revertir, detener el programador, desactivar la tarea mediante el catálogo institucional y conservar filas y eventos si existe historial. La mora diaria, las cuotas y su contabilización siguen dependiendo del flujo de pagos.
