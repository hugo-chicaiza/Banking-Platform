# E7-14 · Fase 2 de órdenes salientes

Base de trabajo `a6d744b3` en el worktree `e7-transferencias-interbancarias`. La fase 2 entrega alta, autorización, consulta, cancelación y compensación. La generación de lotes, liquidación de enviadas, conciliación nocturna y recepción E7-15 corresponden a fases posteriores.

## Circuito monetario

1. El alta valida la agencia operativa asignada, permiso efectivo y rol solicitante. Verifica bandera, regla de E1-11, catálogo, cuenta, cupos, saldo, fecha y cierre mediante E7-01. Un máximo duro se evalúa antes de guardar la intención. El canal saliente debe ser operativo y admitir el adaptador sin jornada; se excluye SIS porque el autorizador omite allí los límites institucionales. La regla necesita umbral explícito.
2. Bajo umbral, la creación confirma en CooperativaDB intención, débito, asiento AC-01, orden, efecto, historial y trabajo de publicación. Al alcanzar el umbral, confirma únicamente la intención congelada y el trabajo de publicación monetaria. Ambos casos devuelven 202 con identificadores durables.
3. E0-08 correlaciona la intención con la operación interna `TIB-MONETARIA`. La intención es inmutable. Antes de aplicar se verifican actor, huella, cuenta, límites, saldo, agencia, permisos y el día contable re-resuelto. La aprobación solo habilita el débito de esa intención. La restricción por intención y el comprobante E0-08 cubren repetición y recuperación después de confirmar.
4. La creación abre otro trabajo E0-08 para `TIB-ORDEN`. La aprobación cambia `Creada` a `Aprobada`, con historial. E0-08 impide autoaprobación por sujeto e ID interno y exige permiso efectivo y asignación a la agencia en ambas decisiones.
5. El creador puede cancelar su orden en `Creada`. Si la publicación aún no ocurrió, el cierre de correlación impide que ocurra tarde. Si ya hay solicitud, E0-08 decide la carrera. Un rechazo autorizado o una cancelación confirmada se observa y genera trabajo de reintegro. La fase de cancelación responde 202 con identificador del trabajo.
6. En compensación se conserva la huella de la contrapartida inversa y el CAPITAL del débito. El trabajador comprueba cuenta, agencia, día, período y líneas vigentes. El efecto I03 usa las primitivas de E7-01 y AC-01 en el mismo commit que el historial y el estado terminal. La etapa de cierre tiene unicidad por orden. Una cuenta cerrada mantiene la orden y la obligación en revisión. Una indisponibilidad temporal o un día en cierre difiere la ejecución; al agotar intentos, el trabajo queda recuperable. El reintegro va por la configuración preservada, independiente de la bandera de altas y del catálogo de otros hitos.

El recuperador se programa por `TIB_RECUPERACION` usando el patrón de exclusión y bitácora de tareas existente. La tarea solo se dispara con el catálogo instalado y activo. La aprobación genérica no permite alta directa de estas dos operaciones.

## API

El [contrato interbancario](../contract/interbancarias.json) describe el catálogo de instituciones, alta y listado de órdenes, detalle con historial, consulta de intención y cancelación. La clave de idempotencia se limita a organización y agencia y la repetición exige misma identidad y huella. Un 202 puede devolver el ID de intención sin ID de solicitud mientras el publicador lo vincula. La consulta de intención o detalle devuelve el progreso de recuperación. Aprobación y rechazo utilizan la bandeja E0-08.

El listado por cursor devuelve hasta 50 órdenes y el ID de la última fila permite continuar. Quien solo posee permiso de creación ve sus propias órdenes. Los perfiles con capacidades de operación o decisión pueden consultar el ámbito operativo asignado. Las respuestas evitan exponer números completos de cuenta destino y documentos de beneficiario.

## Aplicación local y permisos

Aplicar las tres migraciones de [fase 1](E7-interbancarias-fase1.md), luego `202612121530_interbancarias_intencion.up.sql` en CooperativaDB y `202612121540_interbancarias_aprobaciones.up.sql` en SeguridadDB. Cada script tiene `down`, que exige ausencia de datos o historial para retirar estructuras. Las dos banderas de fase 1 conservan su valor inicial apagado.

Se conservan `tib-orden-crear`, `tib-orden:aprobar`, `tib-lote-operar`, `tib-recibidas-preparar` y `tib-recibidas:aprobar`. Las tres últimas capacidades corresponden a acciones futuras o lectura en el ámbito asignado. Se propone `tib-monetaria:aprobar`, **Autorizar débito interbancario**, para que supervisores de agencia designados aprueben el débito previo de otra persona. `caja:aprobar-monetaria` está configurado para el circuito de Caja con jornada; en esta fase no se usa como permiso de órdenes interbancarias. SeguridadDB referencia los permisos; sigue pendiente su concesión efectiva en WorkOS. Ningún rol obtiene esos permisos por defecto en el backend.

## Criterios y pendientes institucionales

La admisión requiere institución, canal, tipo, regla de límites y plantillas vigentes I01–I03. Los tipos de aprobación nuevos son identificadores internos E0-08. Los tipos de transacción, códigos de procesamiento, cuentas y plantillas financieras se configuran por separado. El código no los siembra. Esta versión financiera acepta tarifa efectiva cero. Si se configura una comisión o impuesto, el alta falla cerrada hasta ratificar sus líneas y su política de devolución. El reintegro conserva la obligación si el auxiliar, el día o la cuenta no permiten un asiento seguro.

Antes de habilitar hacen falta convenio, canal y prefijo aprobados, condiciones de presencia y atención, catálogos de instituciones y tipos de cuenta destino, política de comisiones y límites, cuenta de resolución para reintegros que no pueden volver al origen y verificación efectiva de permisos. El punto de lotes y conciliación de E7-12 se revisará en la fase siguiente. Las pruebas de esta fase usan únicamente copias locales y movimientos de QA.
