# E7-14 · Lotes salientes, resultados y conciliación

La fase 3 de [E7-14 #409](https://github.com/hugo-chicaiza/Banking-Platform/issues/409) continúa las [fases 1](E7-interbancarias-fase1.md) y [2](E7-interbancarias-fase2.md). El lote representa un envío simulado. La habilitación institucional requiere certificar la configuración por agencia.

## Corte, lote y archivo

`TIB_HORA_CORTE` es una lista sensible de E0-09 con horas `HH:mm` de Ecuador continental y admite configuración por agencia. La migración registra la definición sin horarios predeterminados. El operador indica uno de los cortes vigentes que ya haya ocurrido y envía `Idempotency-Key`. El servidor toma únicamente órdenes aprobadas a esa hora, debitadas en esa fecha contable o una anterior, pendientes de envío y de la organización y agencia operativas.

Un bloqueo SQL transaccional coordina a los generadores de la misma agencia. En un solo commit se guardan los bytes, SHA-256, cantidad, principal total y miembros, con transición de las órdenes a `Enviada` e historial. La misma clave y corte devuelven el lote original. Una nueva clave para ese corte genera conflicto si ya existe lote. Las órdenes incorporadas conservan su vínculo, aunque posteriormente se confirme o rechace su liquidación.

El formato simulado `TIB-SIM-1` usa UTF-8 sin BOM, coma, comillas dobles según CSV y finales de línea CRLF. El encabezado es `orden,institucion,cuenta_destino,tipo_cuenta_destino,tipo_documento,documento,beneficiario,monto,concepto`. Las filas se ordenan por ID de orden y el monto se representa con dos decimales. Se aplica `celda_csv` de los reportes a cada campo, incluso ante prefijos con controles o BOM. El archivo contiene datos necesarios del beneficiario y se entrega exclusivamente como adjunto autorizado, con `Cache-Control: no-store`, `X-Content-Type-Options: nosniff` y `X-Content-SHA256`. Cada generación y descarga se registra en el historial de CooperativaDB con IDs y actor. Los datos del contenido se conservan exclusivamente en el expediente de negocio y en el adjunto.

## Resultados financieros

`POST /interbancarias/ordenes/{idOrden}/resultado` recibe `Confirmada` con una referencia de liquidación o `Rechazada` con un código activo del catálogo institucional. Devuelve 202 cuando la decisión se registra. Una sola decisión durable por orden y el bloqueo de la orden impiden que rechazo y confirmación compitan por el mismo principal. El detalle expone `idLote` y `estadoResultado`. La misma clave y contenido observan el resultado existente, incluso después de pérdida de respuesta. Si el trabajo está en revisión, esa repetición autorizada solicita procesarlo de nuevo y deja evidencia.

El trabajador confirma I02 mediante AC-01, sin acreditar ni debitar de nuevo la cuenta del cliente. La plantilla de liquidación debe consumir exactamente el principal del auxiliar al que ingresó I01. Para el rechazo, I03 reutiliza la compensación de fase 2 y su contrapartida histórica. Se marca un estado terminal únicamente junto al efecto de cierre, su asiento y el historial dentro del mismo commit. La fecha contable se resuelve al aplicar el efecto. Si se cierra el día, el reintento solo puede operar en una fecha elegible. Una cuenta cerrada o una plantilla inválida conserva la decisión y la obligación. Los fallos se registran por clase, con reintentos espaciados hasta ocho intentos; luego el trabajo permanece visible en `Revision`. Apagar la admisión sigue permitiendo tramitar resultados, reintegros y descargas de lotes existentes.

### Comisiones e impuestos

E7-05 guarda el cobro y el impuesto vinculados al principal mediante `cobro_ventanilla` e `impuesto_comision.persistir`. E7-08 lee los cobros asociados a la operación original y espeja sus asientos para deshacer esos importes. Esa es la fuente histórica que deberá usarse al aplicar `TIB_COMISION_DEVUELVE_EN_RECHAZO`. El rechazo no puede recalcular tarifas ni reutilizar indiscriminadamente el reverso total de caja.

Pendientes de Contabilidad y del área operativa:

- Si la comisión y el impuesto se devuelven juntos, si hay excepciones por clase de rechazo y cómo tratar un impuesto ya declarado.
- Cuentas, contrapartidas, plantillas y comprobantes de cada componente, incluido el reintegro impedido por cierre de la cuenta origen.
- Si la política aplicable se fija al originar el cobro o según la vigencia del rechazo, y quién puede autorizar excepciones.

El alta mantiene bloqueados los cobros distintos de cero. La recuperación del principal sigue su curso. Si aparece un rechazo con cobro histórico, deja además `TIB_COBRO_HISTORICO_REVISION` para atención del componente pendiente. La definición del parámetro se entrega sin un valor institucional.

## Trabajos y cierre de caja

| Trabajo | Programación efectiva | Evidencia |
| --- | --- | --- |
| `TIB_RECUPERACION` | Cada minuto | Recupera publicación, decisión y compensación de E0-08. |
| `TIB_RESULTADOS` | Cada minuto | Aplica resultados posteriores al envío, con reintento durable. |
| `TIB_RECORDATORIO_NO_ENVIADAS` | Cada cinco minutos | Registra un recordatorio interno por orden aprobada vencida y día, consultable en el historial. |
| `TIB_CONCILIACION` | Cada quince minutos, para fechas cerradas anteriores al día local vigente | Recupera cortes omitidos y persiste principal abierto, saldo acreedor neto del auxiliar y diferencia. |

El registro de tareas de SeguridadDB habilita cada disparo y coordina las instancias del backend. CooperativaDB conserva el estado financiero y el historial incluso si el registro administrativo de una ejecución queda incompleto.

La conciliación reconstruye las órdenes `Creada`, `Aprobada` y `Enviada` de la fecha seleccionada a partir de I01 y de la ausencia de I02/I03 hasta esa misma fecha. La compara con todos los movimientos contabilizados del auxiliar hasta esa fecha, incluida la apertura registrada en el libro y los movimientos de reversión. Se usa un auxiliar acreedor imputable y exclusivo del pasivo saliente por agencia, configurado en `InterbancariaAuxiliar`. Un saldo previo sin asiento requiere conciliación institucional. El resultado queda inmutable y las diferencias no generan asientos ni ajustes. El punto `INTERBANCARIAS_ENVIADAS` de E7-12 cuenta las órdenes ya elegibles en el último corte vencido que seguían sin envío a la hora de observación del día. Antes del corte, o sin parametrización, informa `NO_DISPONIBLE`.

## Permisos y OpenAPI

| Capacidad candidata | Alcance |
| --- | --- |
| `tib-orden-crear` | Asesor o Cajero asignado a la agencia. Alta, cancelación y consulta propias. |
| `tib-monetaria:aprobar` | Supervisor designado y asignado. Aprobar el débito previo de otro actor mediante E0-08. |
| `tib-orden:aprobar` | Aprobador interbancario designado y asignado. Decidir la orden de otro actor mediante E0-08. |
| `tib-lote-operar` | Operador designado y asignado. Generar, descargar, consultar motivos y registrar resultados dentro de la misma agencia. La capacidad se reutiliza para estas acciones del mismo expediente. |
| `tib-recibidas-preparar` | Reservada para E7-15. |
| `tib-recibidas:aprobar` | Reservada para E7-15. |

Las asignaciones son candidatas a validación institucional. La autorización exige la capacidad efectiva y la agencia asignada, incluso para ADMIN. La aprobación monetaria y la aprobación de la orden siguen separadas, con prohibición de autoaprobación. Antes de habilitar debe certificarse la asignación efectiva en WorkOS.

El [contrato OpenAPI](../contract/interbancarias.json) añade la generación, descarga, catálogo de rechazos y resultados. Persistir la clave de idempotencia hasta obtener el lote o confirmar el registro del resultado. Después de un 202, consultar el detalle para distinguir decisión pendiente, revisión y cierre contabilizado.

## Migraciones y control de reversión

1. Aplicar primero las migraciones de fases 1 y 2 si faltan en el laboratorio.
2. **CooperativaDB** · `202612121550_interbancarias_envio.up.sql`. Agrega restricciones por corte, inmutabilidad, catálogo de rechazo, resultado durable, auxiliar y evidencia de conciliación, y definiciones E0-09.
3. **SeguridadDB** · `202612121560_interbancarias_tareas.up.sql`. Registra el disparo de resultados, recordatorios y conciliación.
4. Ejecutar los verificadores [CooperativaDB](../scripts/sql/verificacion/e7_interbancarias_cooperativa.sql) y [SeguridadDB](../scripts/sql/verificacion/e7_interbancarias_seguridad.sql). En una instalación nueva aparecen los catálogos y tareas, ambos parámetros quedan sin valor y las banderas de fases previas conservan su configuración.
5. Para retirar una instalación vacía, ejecutar `down` en orden inverso. SeguridadDB protege el historial de tareas. CooperativaDB bloquea la retirada si existen lotes salientes, resultados, conciliaciones, recordatorios, motivos, auxiliares o valores aprobados. Los casos con historial requieren una migración correctiva que preserve evidencia.

## Matriz de aceptación

| Criterio de E7-14 | Evidencia y pendiente |
| --- | --- |
| Validación de cuenta, cupos, monto, autorización independiente y débito atómico | Fase 2, E7-01/E7-06, E0-08 y AC-01 I01. |
| Aprobación de la orden, consulta, historial y cancelación propia con reintegro | Fase 2, con recuperación durable y asiento I03. |
| Lote exclusivo de agencia y corte, CSV simulado y descarga | Fase 3, con concurrencia, SHA-256, neutralización e idempotencia. Pendiente formato de la red institucional. |
| Confirmación y rechazo de enviadas | Fase 3, con exclusión mutua, I02/I03, referencia y motivo. Pendientes catálogo real y plantillas aprobadas. |
| Comisiones y devoluciones | Altas certificables con tarifa cero. Pendientes política, impuestos y matriz de asientos de cobro y reintegro. |
| Órdenes aprobadas no enviadas, conciliación nocturna y fin de día | Fase 3, con recordatorio interno y diferencias auditables al mismo corte. Pendientes certificación del auxiliar, horario y responsables del seguimiento. |
| Habilitación | Pendientes convenio, catálogos, cuentas y plantillas I01–I03, límites, permisos efectivos, responsables, pruebas operativas y volumen real. |
