# Directorio del personal · Integración de frontend #1071

[OpenAPI del directorio](seg-i04.openapi.json) · Backend #1070

## DetalleUsuarioPage

Enviar la cookie de sesión con el cliente habitual y conservar las protecciones de origen. La entidad se toma de la sesión. Nunca enviar IdEntidad, el identificador de WorkOS ni una contraseña. El identificador usuario es el entero institucional.

El administrador con acceso a usuarios.administrar y permiso seg:directorio:solicitar propone cambios. Una persona distinta con seg:directorio:aprobar decide en la bandeja. La sincronización manual requiere seg:directorio:sincronizar. No ofrecer cambios sobre la cuenta propia.

### Solicitar un cambio

`POST /api/v1/usuarios/directorio/movimientos`

Para una baja enviar únicamente la acción y el identificador.

```json
{"accion":"Baja","usuario":42}
```

Para cambiar vigencia enviar el conjunto completo de roles y ambas fechas que deban conservarse. Una fecha omitida se guarda sin límite. Las fechas requieren zona horaria. Desde es inclusiva y hasta es exclusiva. Soporte temporal requiere ambos extremos y desde debe ser anterior a hasta.

```json
{"accion":"Cambio","usuario":42,"roles":["CAJERO"],"desde":"2026-12-01T00:00:00-05:00","hasta":"2026-12-28T00:00:00-05:00","soporte":false}
```

Si la interfaz pide el último día autorizado, convertir al inicio del día siguiente en la zona de la entidad. Un fin ya transcurrido impide ingresar una vez aplicado el movimiento.

Para Alta enviar accion igual a Alta y el objeto alta con username, nombres, apellidos, email, cedula, idAgencia y rol. El esquema UsuarioCreate describe el formato y las agencias adicionales. El alta usa invitación. No enviar usuario ni roles en la raíz para esta acción.

### Confirmar y consultar

Una respuesta HTTP 202 registra una solicitud. Mostrar el estado pendiente y conservar idSolicitud.

```json
{"idSolicitud":123,"estado":"Pendiente","requiereAprobacion":true}
```

Consultar `GET /api/v1/aprobaciones/{idSolicitud}`. Reutilizar la bandeja de aprobaciones y sus acciones aprobar y rechazar para SEG-DIRECTORIO. La baja corta el acceso al aprobarse. Altas y cambios se procesan en la siguiente sincronización de la entidad. Una solicitud aprobada puede seguir pendiente de sincronización.

`POST /api/v1/usuarios/directorio/sincronizar` no lleva cuerpo y devuelve HTTP 200 con un resumen de la entidad.

```json
{"procesados":1,"modificados":1,"errores":0}
```

Si errores es positivo, informar del procesamiento parcial. No repetir la solicitud original. El conteo no identifica qué usuario cambió. Actualizar la ficha y la bandeja. Ante 401 volver al ingreso, 403 indicar falta de autorización, 404 informar que el usuario no está disponible y 409 refrescar antes de reintentar. Mostrar los errores de validación con el formato application/problem+json.

## Límites para ParametrosPage

Esta versión no agrega endpoints de lectura o edición de umbrales, días sin uso, bloqueo, desbloqueo ni excepciones de factores. Tampoco amplía la ficha de consulta con las fechas de vigencia. No simular esos valores, inventar claves de parámetros ni sustituir roles o fechas que el operador no haya confirmado. El formulario de cambio requiere información completa. El bloqueo por eventos del proveedor sigue en #1069. La política MFA sigue en #1068. El criterio completo de #1071 no se cierra con este contrato.
