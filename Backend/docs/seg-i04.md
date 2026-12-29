# SEG-I04 · Preparación de publicación del backend

## 1. Bloqueos y vigencias · #1069

En una ventana sin tráfico ni tareas aplicar las dos migraciones de este documento en orden, con el backend compatible preparado. Aplicar primero `Backend/migrations/seguridad/202612281002_seg_i04_acceso.up.sql` en SeguridadDB. Requiere el esquema multientidad vigente, contexto migration_database confirmado, RLS activo en producción, sesiones E1-07 y catálogo de tareas. Confirmar FILTER y BLOCK en las tablas propias y las organizaciones activas. No cambiar las identidades SQL. Respaldar antes del corte y conservar cortes, eventos y revocaciones en cualquier reversión.

Mantener Hosted AuthKit y sus variables actuales WORKOS_API_KEY, WORKOS_CLIENT_ID, WORKOS_COOKIE_PASSWORD, WORKOS_REDIRECT_URI y WORKOS_ORGANIZATION_ID para la entidad principal. Para las demás entidades usar el registro de organizaciones. No se agrega otro desafío al login.

**Condiciones previas al despliegue**

- En modo ClientId, el backend resuelve el emisor de [AuthKit](https://workos.com/docs/authkit/sessions) por HTTPS en `https://api.workos.com/user_management/<clientId>/.well-known/openid-configuration`, sin redirecciones. Conserva el valor una hora por proceso y cliente. El SDK fija la URL de JWKS. El JWT recibido nunca elige el emisor ni las llaves. Para Legacy o modos alternativos definir `WORKOS_ISSUER` con el emisor verificado del entorno. Probar la salida HTTPS, el login y la renovación en QA. Si falla el descubrimiento sin caché válida, la aplicación devuelve 503.
- Verificar por entidad que no haya KeyUsuario duplicados y que RolesWorkOS concuerde con las membresías, también para invitados. Revisar UltimoAcceso o FechaCreacion antes de activar la tarea. La política deniega cuentas vencidas o sin uso desde la primera petición. La renovación no reinicia auth_time. Mantener los límites nativos de inactividad y duración iguales o inferiores a 15 minutos y 12 horas. El backend respeta límites locales más cortos.
- Ejecutar SEG_INACTIVAR_PERSONAL por entidad y mantener SES_CIERRE_VENCIDAS. La primera se registra activa cada minuto. UmbralPersonal admite 1 a 6, inicial 5. MinutosBloqueo admite desde 30 y DiasSinUso hasta 90. Al desbloquear se requiere autenticación nueva. Para sesiones sin actividad o con duración agotada se reintenta la revocación solo de la sesión invalidada. Probar con cuentas de control antes del despliegue.

[Contrato OpenAPI](seg-i04.openapi.json). Laboratorio desechable desde Backend con `python -m pytest tests/integration/seg_i04_sql_lab.py`. Solo localhost, esquema mínimo con dos entidades, RLS activo, migraciones repetidas, verificadores de grupos, claves y predicados. No sustituye una prueba con el tenant ni una copia integral de las bases.

## 2. Directorio simulado · #1070

Aplicar `Backend/migrations/seguridad/202612281003_seg_i04_directorio.up.sql` después de la migración 1002 incluida en esta entrega. Depende de sus vigencias, cortes de acceso, registro de sesiones y registro de revocaciones. No depende de la excepción MFA. Requiere la cola E0-08 y la política de roles E1-04 (parámetro SQL SEG_POLITICA_ROLES) con niveles, incompatibilidades y privilegios de la entidad. Confirmar la capacidad de invitar y administrar membresías en WorkOS. La tarea SEG_DIRECTORIO_PERSONAL se registra activa por entidad cada minuto.

Todas las rutas administrativas requieren ADMIN, sesión válida, origen permitido y usuarios.administrar si el editor de funciones está activo. Habilitar solo a los responsables los permisos siguientes.

| Operación | Permiso |
| --- | --- |
| POST /api/v1/usuarios/directorio/movimientos | seg:directorio:solicitar |
| Resolver SEG-DIRECTORIO en la cola | seg:directorio:aprobar |
| POST /api/v1/usuarios/directorio/sincronizar | seg:directorio:sincronizar |

Alta usa UsuarioCreate y su rol inicial. Cambio reemplaza la lista de roles y la vigencia. Soporte exige desde y hasta con zona. Baja solo recibe accion y usuario. Una persona distinta aprueba. La baja corta el acceso en la misma transacción de aprobación y encola la revocación remota. Antes de aprobar revisar jornadas, solicitudes en curso y disponibilidad de otro administrador. Altas y cambios se sincronizan tras verificar el contenido, su versión, el comprobante y los permisos. El laboratorio SQL invoca el escritor E8-02 de develop y comprueba el hash, la solicitud y la acción Baja en Auditoria.vw_Bitacora. También ejecuta la sincronización y comprueba el rechazo 401 de la sesión anterior con la autenticación externa simulada.

## Independencia de despliegue

Solo se aplican 1002 y 1003. La baja escribe el corte, la invalidación y la auditoría en la misma transacción. El proceso de inactivación reintenta las revocaciones remotas pendientes. No se instala el consumidor de eventos ni se necesita NOT. Se mantienen Hosted AuthKit y las API de membresías, invitaciones y revocación de WorkOS. El contador local no recibe automáticamente fallos del proveedor. #1069 permanece abierto. #1068 se gestiona por separado.

[Contrato de integración para frontend #1071](seg-i04-frontend.md)
