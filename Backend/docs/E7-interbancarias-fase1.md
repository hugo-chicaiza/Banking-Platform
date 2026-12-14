# E7 interbancarias · Infraestructura común

Base `a6d744b3` en `feat/e7-transferencias-interbancarias`. Esta fase incorpora esquema, recuperación y verificadores. Los consumidores financieros, sus contratos OpenAPI, el registro de operaciones interbancarias y el disparo en el scheduler se incorporan con los flujos que los usan. Actualmente el ejecutor recibe el servicio E0-08 por inyección y procesa un trabajo por llamada. Puede reactivarse tras reinicio sin depender de memoria del proceso. Su puerto de reintegro, inyectable para pruebas, carece de un adaptador financiero en fase 1. Un trabajo que lo necesite queda en `Revision`.

## Propuesta para E7-06 y E7-14

[E7-06 #403](https://github.com/hugo-chicaiza/Banking-Platform/issues/403) exige validación completa y una solicitud antes de registrar el efecto si se alcanza el umbral, rechazo por máximos y revalidación al ejecutar. [E7-14 #409](https://github.com/hugo-chicaiza/Banking-Platform/issues/409) requiere débito al crear la orden y aprobación independiente para enviarla. Son dos decisiones sobre objetivos distintos. El [autorizador SQL](../migrations/cooperativa/202612021400_e7401_autorizador_capas.up.sql) devuelve `RequiereAprobacion` al alcanzar el umbral, aplica máximos antes y distingue el canal SIS. El [núcleo E7-01](../app/modules/transacciones/nucleo.py) decide si solicita antes de registrar y vuelve a validar en ejecuciones aprobadas. El [manejador de Caja](../app/modules/caja/aprobacion_monetaria.py) está ligado a tipos y jornada del flujo VENT.

| Resultado del autorizador | Propuesta de fase 2 |
| --- | --- |
| Denegación por máximo, cupo, saldo, estado, fecha, cierre o configuración | Rechazar antes de generar efecto o solicitar autorización monetaria. Una aprobación tampoco aumenta los máximos. |
| Operación admitida bajo el umbral | Registrar débito, asiento, orden `Creada` y trabajo de aprobación de envío en la misma transacción. |
| Operación admitida que requiere aprobación | Guardar una intención **sin débito, asiento ni orden financiera**. Solicitar aprobación monetaria E0-08 sobre esa intención y responder `202`. El adaptador interbancario reutiliza el autorizador y los controles de E7-06, con un objetivo distinto al envío. Verificar alcance en la agencia y permiso monetario aplicable antes de aplicar. |
| E0-08 aprueba la intención monetaria | Revalidar bajo los bloqueos del núcleo el actor, alcance, cuenta, saldo, cupos, fecha, cierres, comisión y configuración. Si sigue siendo admisible, crear una sola orden debitada y publicar su aprobación de envío. La aprobación de envío confirma elegibilidad para lote y no vuelve a ejecutar el débito. |

Si baja el máximo duro o deja de existir saldo disponible, la ejecución se rechaza sin débito y queda trazada por E0-08. Si cambian datos materiales de la intención o condiciones que la autorización aprobó, la intención queda desactualizada y una nueva requiere evaluación. Un cambio de umbral por sí solo se reevalúa contra la autorización válida de esa intención y la política vigente. Si requiere un alcance o revisión distintos, se pide una nueva decisión explícita. Si llega o baja del umbral con la misma intención ya aprobada, su comprobante sirve solo para esa aprobación pre-débito. La aprobación tampoco autoriza otro monto, cuenta, comisión, destino o fecha fuera de la política aprobada.

La correlación de la intención pre-débito es distinta de la correlación de la aprobación de envío. El comprobante E0-08, una restricción única por intención y la misma clave de idempotencia hacen que la primera etapa produzca como máximo una orden. El trabajo de envío sale del commit de esa orden y nunca abre otra solicitud monetaria. Una intención pendiente asociada a jornada debe participar en los bloqueos de cuadre y cierre de E7-06; se verificará con el contrato de Caja en fase 2. Mantener el canal real y los cupos aplicables; SIS no sustituye las comprobaciones de salida.

Pendiente de aprobación de negocio: qué permiso monetario cubre salida interbancaria y qué condiciones materiales obligan a presentar una nueva intención después de un cambio de fecha o reglas. Hasta resolverlo, ninguna configuración puede habilitar un débito que requiera autorización previa sin una capacidad efectiva de aprobación para ese circuito.

## Archivos y migraciones

| Orden | Base | Migración `up` | Contenido |
| --- | --- | --- | --- |
| 1 | CooperativaDB | `202612121500_interbancarias_infra` | Catálogo vacío, lotes y líneas monoagencia, órdenes, historial, efectos, trabajos y configuración. SHA-256 persistido de los bytes del lote. |
| 2 | SeguridadDB | `202612121510_interbancarias_correlacion` | Vínculo inmutable con E0-08 o cierre previo a publicación. Unicidad en ambos sentidos. |
| 3 | CooperativaDB | `202612121520_interbancarias_banderas` | Dos banderas E0-09 sensibles, con alcance por agencia y valor inicial global `false`. |

Cada script exige confirmar `migration_database` en su sesión. Los `down` de las tablas se niegan si tienen datos. Retiro de una instalación vacía: detener productores y trabajadores, impedir solicitudes de cambio durante la verificación y comprobar en SeguridadDB que las banderas no tengan solicitudes pendientes. Retirar correlación y esquema vacío. En la sesión de CooperativaDB registrar `tib_retiro_banderas=VERIFICADO` y ejecutar el `down` de banderas; se rechazará si existe historial distinto de las semillas. La constancia registra una comprobación externa y no consulta SeguridadDB. El retroceso con datos consiste en detener nuevas operaciones y conservar las obligaciones y la auditoría.

Código en `app/modules/interbancarias/`. El cambio E0-08 agrega una opción interna en `registro.py` y `servicio.py` para confirmar el vínculo en la misma transacción de la solicitud. Las operaciones existentes mantienen la ruta sin vínculo y sus filtros de exclusión. Los verificadores de solo lectura son `scripts/sql/verificacion/e7_interbancarias_cooperativa.sql` y `e7_interbancarias_seguridad.sql`. En CooperativaDB se informan CAT y AC-01 vigentes, cuentas fijas imputables y roles de cuenta por resolver con el producto y cuenta reales. En SeguridadDB se informan catálogo, eventos y tareas existentes o pendientes. No certifican concesiones en WorkOS.

## Recuperación y operación

- La clave y huella distinguen reintento de alteración. La toma persistida tiene plazo y token. Un token anterior no puede cerrar un trabajo reclamado de nuevo.
- El trabajo de publicación o cancelación deja un observador durable. La decisión terminal confirmada se reconcilia aun después de un reinicio. Un reintegro inyectado se confirma con el cierre de su trabajo en la misma transacción; la futura aplicación de AC-01 debe usar esa conexión.
- El cierre contable y otros fallos reintentables vuelven a la cola con espera acotada. Los fallos definitivos y el agotamiento pasan a `Revision` con obligación, error, fecha e intentos preservados. La reactivación interna exige identidad del operador, alcance y motivo.
- La validación de nuevas exposiciones comprueba bandera y las etapas contables requeridas. El trabajador no pasa por esa barrera. La futura compensación valida la decisión, fecha y cierre por su propio circuito. Si falta configuración para aplicar, conserva la obligación abierta para recuperar. Los efectos ya confirmados nunca se borran.

## Matriz de permisos y pendientes

| Capacidad candidata | Uso a registrar en fases financieras | Elegibilidad |
| --- | --- | --- |
| `tib-orden-crear` | Preparar órdenes y cancelar las propias antes de decisión. | Asesor o Cajero según el issue, concesión pendiente. |
| `tib-orden:aprobar` | Aprobar o rechazar el envío por E0-08, con separación de funciones. | Aprobadores designados y con alcance. |
| `tib-lote-operar` | Armar, descargar y registrar resultado de salida. | Operación de salida designada; ratificar segregación interna. |
| `tib-recibidas-preparar` | Cargar y solicitar resolución de tránsito. | Operación de recepción designada. |
| `tib-recibidas:aprobar` | Aprobar recepción, asignación y devolución por E0-08. | Aprobadores designados y con alcance. |

Reutilizar E4-03 y `parametros:aprobar` para sus propios propósitos. La autorización monetaria previa requiere que Seguridad confirme el alcance de E7-06 para los futuros canales interbancarios. La verificación de permisos efectivos y perfiles reales en WorkOS sigue siendo requisito de habilitación.

Quedan pendientes I01–I06, códigos y filas por canal, cortes, formatos, tratamiento de referencias concurrentes, reintegros a cuentas que dejaron de admitir abonos, resolución de revocaciones y política de cierre. También quedan pendientes el registro y la programación de la tarea interbancaria con sus manejadores reales. [Propuesta contable](E7-interbancarias-propuesta-contable.md) · [Diseño técnico](E7-interbancarias-diseno.md)
