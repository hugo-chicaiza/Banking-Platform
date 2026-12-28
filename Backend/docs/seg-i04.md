# SEG-I04 · Preparación de publicación del backend

## 1. Bloqueos y vigencias · #1069

En una ventana sin tráfico ni tareas aplicar las tres migraciones de este documento en orden, con el backend compatible preparado. Aplicar primero `Backend/migrations/seguridad/202612281002_seg_i04_acceso.up.sql` en SeguridadDB. Requiere el esquema multientidad vigente, contexto migration_database confirmado, RLS activo en producción, sesiones E1-07 y catálogo de tareas. Confirmar FILTER y BLOCK en las tablas propias y las organizaciones activas. No cambiar las identidades SQL. Respaldar antes del corte y conservar cortes, eventos y revocaciones en cualquier reversión.

Mantener Hosted AuthKit y sus variables actuales WORKOS_API_KEY, WORKOS_CLIENT_ID, WORKOS_COOKIE_PASSWORD, WORKOS_REDIRECT_URI y WORKOS_ORGANIZATION_ID para la entidad principal. Para las demás entidades usar el registro de organizaciones. No se agrega otro desafío al login.

**Condiciones previas al despliegue**

- En modo ClientId, el backend resuelve el emisor de [AuthKit](https://workos.com/docs/authkit/sessions) por HTTPS en `https://api.workos.com/user_management/<clientId>/.well-known/openid-configuration`, sin redirecciones. Conserva el valor una hora por proceso y cliente. El SDK fija la URL de JWKS. El JWT recibido nunca elige el emisor ni las llaves. Para Legacy o modos alternativos definir `WORKOS_ISSUER` con el emisor verificado del entorno. Probar la salida HTTPS, el login y la renovación en QA. Si falla el descubrimiento sin caché válida, la aplicación devuelve 503.
- Verificar por entidad que no haya KeyUsuario duplicados y que RolesWorkOS concuerde con las membresías, también para invitados. Revisar UltimoAcceso o FechaCreacion antes de activar la tarea. La política deniega cuentas vencidas o sin uso desde la primera petición. La renovación no reinicia auth_time. Mantener los límites nativos de inactividad y duración iguales o inferiores a 15 minutos y 12 horas. El backend respeta límites locales más cortos.
- Ejecutar SEG_INACTIVAR_PERSONAL por entidad y mantener SES_CIERRE_VENCIDAS. La primera se registra activa cada minuto. UmbralPersonal admite 1 a 6, inicial 5. MinutosBloqueo admite desde 30 y DiasSinUso hasta 90. Al desbloquear se requiere autenticación nueva. Para sesiones sin actividad o con duración agotada se reintenta la revocación solo de la sesión invalidada. Probar con cuentas de control antes del despliegue.

[Contrato OpenAPI](seg-i04.openapi.json). Laboratorio desechable desde Backend con `python -m pytest tests/integration/seg_i04_sql_lab.py`. Solo localhost, esquema mínimo con dos entidades, RLS activo, migraciones repetidas, verificadores de grupos, claves y predicados. No sustituye una prueba con el tenant ni una copia integral de las bases.

## 2. Directorio simulado · #1070

Aplicar `Backend/migrations/seguridad/202612281003_seg_i04_directorio.up.sql` después de #1069. Depende de sus vigencias, cortes de acceso, registro de sesiones y cola de avisos. No depende de la excepción MFA. Requiere la cola E0-08 y la política de roles E1-04 (parámetro SQL SEG_POLITICA_ROLES) con niveles, incompatibilidades y privilegios de la entidad. Confirmar la capacidad de invitar y administrar membresías en WorkOS. La tarea SEG_DIRECTORIO_PERSONAL se registra activa por entidad cada minuto.

Todas las rutas administrativas requieren ADMIN, sesión válida, origen permitido y usuarios.administrar si el editor de funciones está activo. Habilitar solo a los responsables los permisos siguientes.

| Operación | Permiso |
| --- | --- |
| POST /api/v1/usuarios/directorio/movimientos | seg:directorio:solicitar |
| Resolver SEG-DIRECTORIO en la cola | seg:directorio:aprobar |
| POST /api/v1/usuarios/directorio/sincronizar | seg:directorio:sincronizar |

Alta usa UsuarioCreate y su rol inicial. Cambio reemplaza la lista de roles y la vigencia. Soporte exige desde y hasta con zona. Baja solo recibe accion y usuario. Una persona distinta aprueba. La baja corta el acceso en la misma transacción de aprobación y encola la revocación remota. Antes de aprobar revisar jornadas, solicitudes en curso y disponibilidad de otro administrador. Altas y cambios se sincronizan tras verificar el contenido, su versión, el comprobante y los permisos. En el laboratorio se captura el evento de auditoría, sin ejecutar el escritor encadenado de producción.

## 3. Recepción de eventos y avisos pendientes · #1069 y #1070

Aplicar `Backend/migrations/seguridad/202612281005_seg_i04_eventos.up.sql` después de 1002 y 1003. La migración 1004 pertenece a #1068 y queda excluida. Usar la guarda `Backend/scripts/sql/multientidad/confirmar_base.sql` en cada sesión con el nombre real de SeguridadDB. Las tres migraciones se pueden repetir. Confirmar la clasificación técnica de CursorWorkOS y RecepcionWorkOS, que solo contienen referencias de control del flujo. EventoPersonal, SesionPersonal y DirectorioPersonal son propias con RLS. Antes de reabrir tráfico comprobar IngresoPersonalUTC, OrigenUTC, permisos, tareas, aprobaciones y una prueba con dos entidades.

### Activación controlada de WorkOS

- `SEG_EVENTOS_WORKOS` se crea inactiva, sin ejecución manual, en el catálogo existente. Solo la entidad principal ejecuta la tarea global. Revisar el estado efectivo de Sistema.Tarea y Sistema.TareaEntidad de la principal. La operación normal de desarrollo debe dejarlo en I. El resto de tareas locales conserva su calendario.
- No se registra webhook ni se configura un secreto nuevo. La ruta de recepción anterior se retiró. La tarea usa la [Events API](https://workos.com/docs/events/data-syncing/events-api) y el transporte autenticado del cliente compartido. El discriminador de eventos del SDK 5.46.0 no admite los eventos authentication_factor.*. Por eso se accede al transporte interno del SDK con un esquema local. Revalidar esa adaptación si se actualiza la dependencia.
- Antes de activar verificar en QA el acceso de la clave a GET /events y los permisos de listar y revocar sesiones, los tipos de evento y la identificación de usuario y organización. Comprobar la protección preventiva del proveedor, el margen entre fallo y bloqueo, los eventos fuera de orden, la caducidad de la sesión y los reintentos en dos entidades. Con autorización operativa, habilitar la tarea en el catálogo de la principal y supervisar su primera ejecución. Para pausar, volver a I conservando el cursor.
- Cadencia nominal de 60 segundos más publicación, ejecución y posibles reintentos. Cada pasada consume hasta diez páginas de cien eventos. No se garantiza un límite superior de latencia. El primer arranque crea un punto de inicio UTC y no importa el historial previo. El ejecutor usa sp_getapplock. La actualización del cursor usa bloqueo de actualización y comprueba el cursor anterior en la misma transacción que los efectos locales. Una interrupción conserva el último evento confirmado.
- Una respuesta de petición inválida con cursor al inicio intenta recuperar desde la última fecha con un minuto de solape, sin retroceder antes del arranque. El historial usa ventanas de hasta 29 días. Si el rango supera los 90 días, conciliar manualmente antes de restablecer el consumo. Ante caídas o límites de API conservar el cursor y revisar la siguiente ejecución. No borrar recepciones al reintentar.
- Revisar ConsultaUTC, UltimoOrigenUTC y los resultados Ambigua, SinIdentidad, SinVinculo y SesionInvalida en RecepcionWorkOS. Son incidencias que requieren conciliación. No se modifica ninguna cuenta por correo o por una identidad ambigua. Una incidencia registrada no se reaplica automáticamente tras corregir el vínculo. El contador ignora fallos anteriores al último ingreso correcto local y conserva el aviso. El [catálogo de WorkOS](https://workos.com/docs/events) aún no garantiza authentication.mfa_failed.
- Para #836, #837 y #844, NOT debe usar `avisos_personal.pendientes` por entidad y confirmar con `confirmar_encolado` dentro de la misma transacción que su inserción durable. Deduplicar por entidad y evento. Avisado indica traspaso a la cola, nunca entrega acreditada. Hasta entonces los avisos permanecen pendientes sin llamadas a servicios paralelos. El futuro canal independiente debe resolver contactos verificados y conservar evidencia y reintentos. El fallo de un aviso no aplaza el bloqueo local.

## Registro para Notion

| Funcionalidad | Estado | Requisito y evidencia pendiente |
| --- | --- | --- |
| Hosted AuthKit, TOTP y desafíos sensibles | Flujo conservado | #1068 separado. Confirmar el emisor y las sesiones del entorno |
| Vigencia, desuso y soporte | Desplegable con migraciones y tareas locales | SEG-012, PCI DSS 8.2.5 y 8.2.7, PCI-CPL 6.4.a, K-TAR-38/39. Vigilancia de terceros parcial |
| Bloqueo por intentos | Parcial, consumo apagado | SEG-011, ASVS 5.0.0 6.3.1, PCI DSS 8.3.4, PCI-CPL 6.4.b/c, K-ACC-01/02 y K-TAR-43. Verificar fallos completos y bloqueo oportuno en origen |
| Inactividad y revocación | Local desplegable, remota parcial | ASVS 7.4.2, PCI DSS 8.2.8, PCI-CPL 6.3.a, NIST-63B 2.3.3, K-ACC-33/36 y K-TAR-40. Verificar cierre en proveedor |
| Tokens | Desplegable con validación en QA | ASVS 6.8.2, 9.2.1, 9.2.3. Confirmar emisor, vigencia y destinatario reales |
| Directorio simulado y aprobaciones | Local desplegable, sincronización externa parcial | SEG-008 y SEG-012, PCI DSS 8.2.1 y 8.2.4, PCI-CPL 6.4.d, K-ACC-70 y K-TAR-37. Validar invitaciones, roles y bajas en QA |
| Avisos | Parcial, pendiente NOT y canal real | ASVS 6.3.5 y 6.3.7, K-ACC-16. No considerar la persistencia como evidencia de entrega |

Marco de trazabilidad de #1067, #1069 y #1070 según los issues. ASVS 5.0.0 L2, PCI DSS y SEPS 2026-0157 y 2026-0159. Las referencias identifican controles sujetos a revisión y no constituyen certificación.
