# E7-14 y E7-15 · Diseño técnico para aprobación

Base de revisión `origin/develop` `a6d744b3`. Propuesta para [E7-14 #409](https://github.com/hugo-chicaiza/Banking-Platform/issues/409) y [E7-15 #410](https://github.com/hugo-chicaiza/Banking-Platform/issues/410). Los nombres de objetos, estados de interfaz y slugs se revisarán antes de implementar. La [propuesta contable](E7-interbancarias-propuesta-contable.md) se aprueba por separado.

## Consistencia entre bases

CooperativaDB guarda el estado operativo y los efectos financieros. SeguridadDB conserva la identidad, la solicitud y su decisión. El comprobante `Seguridad.AprobacionAplicada` en la base destino vincula una aplicación efectiva con la decisión de E0-08. Cada base confirma mediante transacciones propias.

### Alta y publicación de una orden saliente

1. El productor autentica al actor, valida el permiso efectivo, organización y agencia, y comprueba bandera, cuenta, saldo, límites, fecha contable, cierres y configuración. La orden lleva clave de idempotencia y huella del cuerpo canónico. Un reintento autorizado con la misma clave y huella recupera la orden original, aunque aún falte el vínculo de aprobación. La misma clave con distinta huella devuelve conflicto.
2. En **una transacción de CooperativaDB** quedan el débito por E7-01, el asiento AC-01, la orden `Creada`, su evento y una fila durable de trabajo para registrar la solicitud. Si un paso falla, todo revierte. La respuesta `202` identifica la orden y expone si la solicitud sigue pendiente de enlace.
3. El publicador procesa la fila con una toma de trabajo de plazo limitado y token de reclamación. Revalida identidad y acceso conforme a E0-08 y usa una clave de correlación estable de la orden. En **una transacción de SeguridadDB** persiste el vínculo de correlación y crea la solicitud mediante el flujo existente. La huella de la solicitud identifica el plan y la versión de negocio. Una correlación ya registrada devuelve la misma solicitud, incluso si fue resuelta. Una huella distinta bajo la misma correlación queda en revisión.
4. En otra transacción de CooperativaDB, el publicador guarda el identificador de solicitud y confirma el trabajo. El vínculo de SeguridadDB permite recuperar el identificador si se perdió la respuesta después de su commit. La toma de trabajo vence y puede retomarse tras un reinicio. La unicidad de negocio protege los efectos aunque dos procesos alcancen la misma operación tras un vencimiento.

La integración con E0-08 será optativa para las operaciones interbancarias. La propuesta es añadir un punto de entrada interno para registrar la correlación y la solicitud en la misma transacción, reutilizando la validación, auditoría y persistencia actuales. La API genérica no construirá ni debitará órdenes. La versión de negocio excluye campos técnicos como el vínculo, la toma de trabajo y el contador de reintentos. La validación del plan financiero se realiza en CooperativaDB.

El publicador y el reconciliador confirman la toma de trabajo antes de llamar a la otra base. Cada transición local se valida de nuevo después de esa llamada. La correlación vincula organización, operación, agencia, objetivo, creador y huella, y se consulta aun cuando la decisión ya sea terminal. Las llamadas HTTP ambiguas devuelven la operación existente por su clave, con el estado técnico real.

### Decisión, cancelación y reintegro

- **Con solicitud vinculada**, la fila de E0-08 arbitra aprobación, rechazo y cancelación con bloqueo y transición desde `Pendiente`. La cancelación verifica autor, identidad, permiso y alcance. La aprobación verifica otra persona por sujeto WorkOS e ID interno. Solo se avanza con una decisión persistida. La solicitud aprobada se aplica a la orden bajo el patrón de comprobante E0-08.
- **Si aún no existe solicitud**, la cancelación puede registrar el cierre de la correlación bajo el mismo bloqueo que usa el publicador en SeguridadDB. Ese cierre impide una publicación tardía. Si el publicador ya creó la solicitud, la cancelación se resuelve sobre esa fila. Un intento con resultado incierto queda pendiente de reconciliar. Si la aprobación ganó la carrera, la cancelación devuelve conflicto y no genera reintegro.
- **Reintegro.** Una decisión de rechazo o cancelación registrada habilita una compensación en CooperativaDB. El reconciliador detecta decisiones sin reflejar, incluidos estados terminales, y reaplica con la misma identidad de evento. Bajo el bloqueo de la orden valida la decisión, el estado y el comprobante, y confirma juntos crédito, asiento de compensación, evento y estado terminal. La liquidación y el reintegro compiten por un único efecto de cierre por orden. Error temporal, cierre contable o respuesta incierta dejan el trabajo pendiente y visible.
- **Acceso revocado o solicitud fallida.** Una revocación permanente o una decisión `Fallida` sin efecto no borra una exposición. La operación queda bloqueada para envío y visible para una resolución autorizada. La institución debe confirmar quién decide el reintegro en estos casos. Nunca se publica una aprobación con identidad prestada ni se interpreta una indisponibilidad como revocación.
- **Observabilidad.** Guardar intentos, próxima ejecución, categoría de error, correlación y estado. Escalar los casos que excedan el límite operativo sin descartar la obligación. El trabajador procesa solo intenciones registradas y decisiones autorizadas. Las bitácoras evitan datos de cuenta y documentos completos.

El descarte genérico de E0-08 confirma la decisión antes del efecto en la otra base. Su recuperación principal consulta `Pendiente` y `Aprobada`. El reconciliador interbancario cubrirá las decisiones terminales propias sin alterar el comportamiento de otros consumidores. [Servicio de aprobaciones](../app/modules/aprobaciones/servicio.py) · [Tareas de recuperación](../app/modules/aprobaciones/tareas.py)

## Máquinas de estados

### E7-14 · Orden

| Desde | Acción y precondición | Hacia y efecto |
| --- | --- | --- |
| Sin orden | Crear una vez, con prevalidación y configuración completa | `Creada`. I01, transacción y trabajo de publicación en un mismo commit. |
| `Creada` | Aprobación E0-08 aplicada por una identidad distinta | `Aprobada`. Registrar decisión y comprobante, sin un segundo débito. |
| `Creada` | Cancelación del creador o rechazo de un aprobador autorizado | `Cancelada` o `Rechazada` solo al confirmar I03. Hasta entonces la orden sigue abierta para conciliar y el avance de reintegro se expone por separado. |
| `Aprobada` | Incluir al corte en un lote elegible | `Enviada` al confirmar en el mismo commit el lote, sus miembros y los bytes exactos del CSV. |
| `Enviada` | Confirmar resultado, con autorización y referencia de liquidación | `Confirmada` con I02. |
| `Enviada` | Registrar rechazo, con autorización y motivo | `Rechazada` con I03. |

Los estados terminales solo admiten lectura, historial y repetición idempotente de la acción ganadora. Un nuevo cierre incompatible devuelve conflicto. La orden tiene estado de negocio y estados técnicos separados para enlace, decisión y reintegro. El lote saliente queda descargable después de su commit. La descarga lee los bytes guardados, con su versión de formato, cantidad, total y SHA-256, y no cambia los estados.

### E7-15 · Lote y líneas

| Entidad | Transición propuesta |
| --- | --- |
| Lote entrante | Validado → Pendiente de aprobación → Aprobado → Aplicado. Un rechazo o cancelación válidos antes de aplicar cierran el lote sin efectos. Reusar E0-08 para decisión, aplicación y recuperación. |
| Línea aceptada para el lote | Pendiente → Aplicada a cuenta elegible o En tránsito. Revalidar la cuenta durante la aplicación, incluido el abono a bloqueadas cuando el resto de controles lo permita. Un error técnico o contable revierte la aplicación y no clasifica la línea en tránsito. |
| Línea inválida o duplicada | Rechazada en la validación con motivo visible. Un duplicado detectado al aplicar se trata según el contrato acordado; la restricción única impide el segundo crédito en todos los casos. |
| Línea en tránsito | Una resolución activa por línea. Una asignación o devolución aprobada consume el tránsito una vez y deja la línea `Asignada` o `Devuelta`. Un rechazo de la solicitud de resolución deja la línea en tránsito. |

Propuesta inicial para aprobación: un lote entrante aplica sus efectos financieros, historial y comprobante E0-08 en una sola transacción con tamaño acotado. Validar con el volumen máximo y acordar con Operaciones la política ante una referencia duplicada que aparezca entre carga y aplicación. El registro individual usa la misma validación y ruta de aprobación.

## Esquema propuesto

| Base y objeto conceptual | Datos y garantías |
| --- | --- |
| CooperativaDB · `Catalogo.InstitucionFinanciera` | Código de red, nombre, estado y ámbito de catálogo aprobado. |
| CooperativaDB · `Transacciones.OrdenInterbancaria` | Organización, agencia, cuenta origen, institución, destino, datos protegidos del beneficiario, principal, comisión, fecha contable, creador, estado, versión, transacción inicial, correlación y vínculo de aprobación. Unicidad por organización, agencia e idempotencia. |
| CooperativaDB · `Transacciones.LoteInterbancario` y miembros | Sentido, organización, agencia o ámbito explícito, corte, versión de formato, hash, cantidad y monto. El contenido exacto descargable se confirma con los miembros. Un vínculo único impide dos lotes salientes por orden. |
| CooperativaDB · `Transacciones.TransferenciaRecibida` | Línea, referencia original y normalizada, cuenta destino, importe, motivo de tránsito, estado y vínculos de aplicación y resolución. Unicidad de referencia según la red y organización acordadas. Persistir evidencia de las líneas rechazadas separada del registro que reserva la referencia financiera. |
| CooperativaDB · historial y efectos financieros | Eventos de solo inserción con actor, agencia, fecha contable y UTC, transición, motivo y correlación. Efectos con unicidad por entidad y etapa, vínculos a transacción y asiento. Cierre saliente único para liquidación o reintegro y resolución de tránsito única para asignación o devolución. |
| CooperativaDB · registro durable de trabajo y resultado de conciliación | Operación, clave estable, tipo de trabajo, intentos, plazo y token de toma, próxima ejecución, estado y error. Resultados de conciliación por fecha, corte y alcance con referencias y diferencias. |
| CooperativaDB · configuración interbancaria y E0-09 | Resolución por contexto, evento y vigencia a tipos, canales y familias de plantilla aprobados. Parámetros de corte, archivo y política comercial. Banderas sensibles por agencia, globales apagadas. |
| SeguridadDB · catálogo, auditoría y correlación | Registro de operaciones y eventos nuevos. Correlación única por organización y operación, enlazada a la solicitud E0-08 o a un cierre que impide publicarla. Sin claves foráneas entre bases. |

Usar bloqueos SQL de transacción o actualización condicional con estado y versión esperados. El mismo bloqueo de la orden gobierna los efectos que compiten. Procesar miembros en un orden estable al tomar varios bloqueos. La unicidad sigue siendo el control final para reintentos y concurrencia. Las migraciones serán aditivas y sus reversiones se negarán si hay órdenes, movimientos, registros de auditoría o exposiciones que deban conservarse. El retroceso operativo apaga la admisión y conserva historial y conciliación.

## Habilitación y permisos

Aplicar el patrón D10 de E0-09 con dos banderas sensibles para salida y recepción, por agencia, con valores globales iniciales apagados. Habilitar por `PAR-EDITAR` y aprobación independiente. Falta de bandera, configuración, permiso o alcance impide iniciar la operación. Propuesta para el apagado: detener altas y nuevas exposiciones, conservar consultas autorizadas y la reconciliación de efectos confirmados. La compensación de una exposición existente sigue un circuito restringido con decisión válida, fecha y cierre comprobados, según política de apagado por aprobar.

La revisión mantiene cinco capacidades candidatas. `parametros:aprobar` y los permisos E4-03 se reutilizan para sus tareas de configuración. `trx-comprobante` aplica al comprobante individual si se expone por su ruta existente. Las capacidades de caja, transferencia interna y exportación general tienen un alcance distinto. Ninguna asignación de WorkOS queda verificada por una referencia en código.

| Slug candidato | Nombre y descripción | Operación y candidatos |
| --- | --- | --- |
| `tib-orden-crear` | Preparar orden interbancaria. Crear o cancelar órdenes propias en el alcance autorizado. | Alta y cancelación salientes. Asesor y Cajero son candidatos del issue. |
| `tib-orden:aprobar` | Decidir orden interbancaria. Aprobar o rechazar una orden de otra persona. | E0-08 para órdenes. Aprobadores que designe la institución. |
| `tib-lote-operar` | Operar lotes salientes. Generar y descargar lotes autorizados y registrar el resultado del envío. | Lote, archivo, confirmación y rechazo tras envío. Operadores salientes designados. Ratificar si descarga y liquidación requieren perfiles distintos. |
| `tib-recibidas-preparar` | Preparar transferencias recibidas. Cargar archivos o preparar resoluciones de tránsito. | Carga, asignación y devolución como solicitudes. Operadores receptores designados. |
| `tib-recibidas:aprobar` | Aprobar transferencias recibidas. Decidir lotes y resoluciones de otra persona. | E0-08 para lotes y tránsito. Aprobadores designados. |

SeguridadDB registra roles de ejecución ratificados y permiso efectivo por operación. El backend exige autorización explícita en cada ruta y revalida al decidir. Para la primera entrega, se propone un ámbito de una agencia por lote; un lote interagencia requerirá una política que compruebe todas las agencias afectadas. El contrato expone acciones permitidas e indicadores de E0-08 para el frontend. La verificación efectiva en WorkOS queda como requisito de habilitación.

## Fases y evidencia de aceptación

1. Infraestructura común, migraciones locales, catálogos sin habilitar, idempotencia, correlación y reconciliador. Probar los cortes entre commits y el reinicio del trabajador.
2. E7-14 alta, aprobación, cancelación y reintegro. Probar rollback de débito y asiento, autoaprobación, repetición de alta y carrera aprobación–cancelación–rechazo.
3. E7-14 lotes, archivo, confirmación, rechazo y conciliación. Probar generación concurrente, identidad exacta de bytes y hash, neutralización CSV, cierre concurrente y conciliación al corte.
4. E7-15 recepción, validación y aplicación. Probar archivo inválido o excesivo, duplicados dentro y entre lotes, cambio de estado de cuenta, caída de aplicación y repetición.
5. E7-15 resolución y conciliación. Probar carrera asignación–devolución, recuperación de autorización y efecto único.
6. Alimentar el punto interbancario de E7-12. Probar compatibilidad del contrato, ámbito por agencia y distinción entre no disponible y conciliado.

Todas las fases incluyen comprobaciones de permisos y alcance, bandera apagada, configuración incompleta y cierre contable. Las pruebas SQL usan copias locales con datos sintéticos. OpenAPI se actualizará en cada fase implementada.
