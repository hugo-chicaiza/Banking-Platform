# E9-04 · Solicitudes de crédito

La ficha del cliente permite simular, registrar y evaluar solicitudes, consultar el historial y desistir con motivo. El registro usa la situación financiera y el reporte de buró vigentes, comprueba la cuenta de ahorro destino y guarda la evaluación del procedimiento instalado. El historial conserva el resultado, el motivo y las cifras. Los aprobadores ven en la API las solicitudes en revisión cubiertas por su nivel institucional y por la configuración de crédito.

## Orden de despliegue

Con las migraciones de E9-01, E9-02 y E9-03 ya aplicadas:

1. En **CooperativaDB**, aplicar `202611301230_creditos_solicitudes.up.sql`.
2. En **SeguridadDB**, aplicar `202611301230_creditos_solicitudes_eventos.up.sql`.
3. Desplegar backend y luego frontend.

En SSMS, ejecutar en la misma pestaña `EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'CooperativaDB';` antes del primer archivo. En la pestaña de SeguridadDB, usar `@value=N'SeguridadDB'` antes del segundo.

La primera migración conserva el evaluador existente. Si detecta solicitudes abiertas duplicadas para el mismo cliente y subproducto, revierte la transacción y reporta el problema para conciliación.

## Trazabilidad

El middleware registra el identificador de la petición en el log técnico y lo devuelve en `X-Request-Id`. Los errores incluyen `traceId`. El registro, la evaluación y el desistimiento escriben eventos correlacionados dentro de la misma transacción, con el identificador de la solicitud y su estado.

La vinculación de garantes y las reglas que determinan cuándo exigirlos siguen pendientes. El formulario disponible cubre el flujo sin garante.
