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

En Créditos → Configuración → Condiciones, cada subproducto puede declarar garante personal no exigido, obligatorio siempre o condicional. En el modo condicional se exige al alcanzar cualquiera de los umbrales configurados, por monto o por porcentaje de cuota sobre capacidad de pago. Se aplica la versión aprobada vigente para la fecha contable. Las versiones anteriores se siguen leyendo. Una solicitud que supera la evaluación debe tener una regla explícita para continuar.

La exigencia de garante no cambia el máximo de cuota sobre capacidad. El historial guarda la política y los valores aplicados. Mientras el flujo de validación y vinculación de E9-05 esté pendiente, una solicitud elegible que exige garante devuelve `GARANTE_REQUERIDO` y la transacción se revierte. Las garantías sobre bienes y la antigüedad del negocio requieren sus propias reglas y evidencia.
