# SEG-I04 · Preparación de publicación del backend

## 1. Bloqueos y vigencias · #1069

Aplicar primero `Backend/migrations/seguridad/202612281002_seg_i04_acceso.up.sql` en SeguridadDB. Requiere el esquema multientidad vigente, contexto migration_database confirmado, RLS activo en producción, sesiones E1-07 y catálogo de tareas. Confirmar FILTER y BLOCK en las tablas propias y las organizaciones activas. No cambiar las identidades SQL. Respaldar antes del corte y conservar cortes, eventos y revocaciones en cualquier reversión.

Mantener Hosted AuthKit y sus variables actuales WORKOS_API_KEY, WORKOS_CLIENT_ID, WORKOS_COOKIE_PASSWORD, WORKOS_REDIRECT_URI y WORKOS_ORGANIZATION_ID para la entidad principal. Para las demás entidades usar el registro de organizaciones. No se agrega otro desafío al login.

**Condiciones previas al despliegue**

- Configurar WORKOS_ISSUER con el valor exacto del entorno. Para el modo ClientId consultar https://api.workos.com/user_management/<clientId>/.well-known/openid-configuration y confirmar el dominio. Para modo alternativo consultar la configuración real. Nunca inferirlo del JWT recibido. Sin esta variable se rechaza el acceso. Comprobar en QA firma RS256, issuer, client_id, sub, sid, org_id, auth_time, exp e iat en ingreso y renovación. Validar aud si existe. Ver [sesiones de AuthKit](https://workos.com/docs/authkit/sessions).
- Verificar por entidad que no haya KeyUsuario duplicados y que RolesWorkOS concuerde con las membresías, también para invitados. Revisar UltimoAcceso o FechaCreacion antes de activar la tarea. La política deniega cuentas vencidas o sin uso desde la primera petición. La renovación no reinicia auth_time. Mantener los límites nativos de inactividad y duración iguales o inferiores a 15 minutos y 12 horas. El backend respeta límites locales más cortos.
- Crear la suscripción POST /api/v1/auth/eventos-workos, sin sesión de navegador, con firma WorkOS-Signature y WORKOS_EVENTOS_SECRET. Confirmar en el [catálogo de eventos](https://workos.com/docs/events) y en QA qué eventos se emiten. Para el flujo actual se necesita authentication.password_failed con user_id. Se admiten también los fallos publicados de passkey, sso, oauth, magic_auth, email_verification y mfa, además de user.updated y authentication_factor.created, authentication_factor.verified y authentication_factor.deleted. No dar por disponible authentication.mfa_failed. Los eventos sin usuario conocido no se atribuyen por correo. Si falta organización y hay más de una entidad posible se rechazan. Comprobar limitación en origen para fallos no publicados, ambiguos o retrasados. El contador es por entidad y usuario, deduplicado por evento, en orden de recepción.
- Configurar PERSONAL_AVISOS_URL y PERSONAL_AVISOS_SECRET. POST HTTPS con Bearer, entidad, usuario, tipo y evento. El receptor independiente debe resolver el contacto previamente verificado, deduplicar por entidad y evento y confirmar con 2xx. Supervisar pendientes en Seguridad.EventoPersonal. Comprobar permisos de listar y revocar sesiones en WorkOS. El bloqueo local prevalece durante una caída.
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
