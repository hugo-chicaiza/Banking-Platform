# Directorio del personal · Integración de frontend #1071

[OpenAPI de acceso y directorio](seg-i04.openapi.json) · Backend #1069 y #1070

## LoginPage · Bloqueo temporal · #1069

Tras superar los intentos permitidos la cuenta queda bloqueada durante el plazo configurado. Si la persona completa el ingreso en AuthKit mientras dura el bloqueo, el callback vuelve a `/login` con la hora de desbloqueo:

```text
/login?error=BLOQUEO_TEMPORAL&bloqueoHasta=2026-12-31T04%3A30%3A00%2B00%3A00&intento=3f0c2a52-7d5e-4c0c-9b0e-1f2a3b4c5d6e
```

| Parámetro | Contenido |
|---|---|
| `error` | `BLOQUEO_TEMPORAL` |
| `bloqueoHasta` | Fin del bloqueo, ISO 8601 en UTC con zona y sin fracciones. Se redondea al segundo superior |
| `intento` | El mismo valor que el frontend envió a `/auth/login`. Falta si no se envió o no era válido |

### Comprobar que el aviso es auténtico

Cualquiera puede escribir los parámetros de una URL. El aviso solo es válido si corresponde a un ingreso iniciado en esa pestaña.

1. Al pulsar «Iniciar sesión», generar `intento` con `crypto.randomUUID()`, guardarlo en `sessionStorage` y navegar a `GET /api/v1/auth/login?return_to=…&intento=…`. Se aceptan de 22 a 64 caracteres `A-Z a-z 0-9 _ -`. Un valor distinto se ignora y el ingreso continúa.
2. El backend lo guarda en la cookie `__Host-oauth_state`, que JavaScript no puede leer. Solo lo devuelve junto a `BLOQUEO_TEMPORAL`. No concede acceso ni sustituye a `state` ni a PKCE.
3. En `/login`, leer y borrar el valor guardado una sola vez, y quitar los tres parámetros de la URL.
4. Mostrar la hora solo si `intento` coincide y `bloqueoHasta` tiene zona y es futura. En cualquier otro caso mostrar el mensaje de `CREDENCIALES_INVALIDAS`, sin afirmar que hay un bloqueo.
5. No enviar `intento` ni la hora a telemetría. La cuenta atrás es informativa: el servidor decide cada ingreso.

### Cuándo se informa

Solo con la identidad verificada en el canje, un ingreso de los últimos cinco minutos y la MFA exigida ya cumplida, y si el bloqueo por intentos es la única causa que impide entrar. Una baja, una cuenta inactiva, una vigencia no iniciada o terminada, el desuso, un corte de sesiones posterior o un cambio de roles devuelven `CREDENCIALES_INVALIDAS`, aunque la cuenta también esté bloqueada.

No se avisa antes del segundo factor: Hosted AuthKit no documenta un punto de control entre la contraseña y el TOTP, y hacerlo confirmaría a quien solo tiene la contraseña que es correcta.

### Qué recibe un usuario bloqueado

Sin cambios de rutas ni de esquemas. El aviso de `BLOQUEO_TEMPORAL` puede llegar en el mismo ingreso que sigue a los fallos, sin esperar a la tarea.

Con una sesión abierta, la petición siguiente a un bloqueo o una baja devuelve 401 y borra la cookie. `code` es `SESION_REVOCADA`. Antes podía llegar `SESION_EXPIRADA` tras una baja o un bloqueo por intentos.

Una pantalla sin peticiones no se entera hasta la siguiente. Con actividad, el cliente renueva la sesión cada dos minutos (`RENOVAR_TRAS_MS`), y ese es el tiempo que se percibe. Ninguna operación se acepta mientras tanto. Para mostrarlo antes, revisar accesos con `GET /api/v1/auth/me` cuando haya actividad y hayan pasado 30 s desde la última revisión. No usar un temporizador sin actividad: cada petición cuenta como actividad e impediría el cierre por inactividad.

## Cerrar sesión y cambiar de cuenta · #1069

- Tras `POST /auth/logout`, navegar siempre a `logoutUrl` con `window.location`. No sustituirla por `/login` ni abrirla con `fetch`: esa navegación es la que cierra la sesión de AuthKit. Ahora también llega cuando la sesión estaba revocada, vencida o no se podía validar.
- Tras un 401 o un ingreso rechazado, `GET /auth/login` puede volver una vez a `/login`, sin `error`, después de cerrar la sesión de AuthKit. La llamada siguiente va al Hosted UI.
- Para evitar la segunda pulsación, guardar en `sessionStorage` el ingreso en curso y su hora antes de navegar a `/auth/login`. Si `/login` carga sin `error` y la marca tiene menos de 30 s, borrarla y repetir la navegación una sola vez, con el mismo `return_to` y un `intento` nuevo. Con `error`, borrar la marca y mostrar el aviso.
- No cerrar la sesión automáticamente al abrir `/login?error=…`: cualquiera puede escribir esa URL.

## Integración en Usuarios

No hay un módulo de directorio aparte. Todo está en `/api/v1/usuarios` y la aprobación en `/api/v1/aprobaciones`.

| Necesidad | Ruta |
|---|---|
| Listar y buscar personal | `GET /usuarios`, `POST /usuarios/busqueda` |
| Ficha y estado de acceso | `GET /usuarios/{idUsuario}`, `GET /usuarios/{idUsuario}/acceso` |
| Alta, cambio de roles o vigencia, baja laboral | `POST /usuarios/directorio/movimientos` |
| Otorgar Administrador | `PUT /usuarios/{idUsuario}/roles` |
| Aplicar altas y cambios aprobados | `POST /usuarios/directorio/sincronizar` |
| Bloquear, inactivar o reactivar | `PATCH /usuarios/{idUsuario}` |
| Desbloqueo por intentos | `POST /usuarios/{idUsuario}/acceso/desbloquear` |

`GET /seguridad/directorio-usuarios` es la consulta de auditoría, no el directorio corporativo. La baja laboral no se sustituye con `estado: "Inactivo"`: solo la baja impide la reactivación.

### Cambio de roles

Todo cambio de roles de un usuario existente requiere la aprobación de otra persona, también asignar o retirar roles no privilegiados. `PUT /usuarios/{idUsuario}/roles` no aplica cambios: responde 202 con `idSolicitud`, o 200 solo si los roles ya son los pedidos.

| Cambio | Solicitud que crea `PUT /roles` | Se aplica |
|---|---|---|
| Otorga `ADMIN` | `SEG-ADMIN-ROL` | Al aprobar |
| Agrega un rol privilegiado de la política activa | `SEG-USUARIO-ROLES` | Al aprobar |
| Cualquier otro, incluida toda retirada | `SEG-DIRECTORIO`, con `seg:directorio:solicitar` | En la sincronización siguiente a la aprobación |

Hay una sola solicitud de acceso pendiente por persona. Si existe otra, de cualquiera de las tres, la respuesta es 409 `SOLICITUD_YA_PENDIENTE`. Lo mismo ocurre con dos altas del mismo correo por vías distintas. La baja laboral no espera por `SEG-ADMIN-ROL` ni por `SEG-USUARIO-ROLES`. Si hay un movimiento de directorio pendiente, primero se cancela o se rechaza; bloquear o inactivar con `PATCH /usuarios/{idUsuario}` sigue siendo inmediato.

`POST /usuarios/directorio/movimientos` rechaza con 422 `ADMIN_POR_SEPARADO` un `Cambio` que otorga `ADMIN`: se solicita en `PUT /roles`, para que tenga una única aprobación. Conservar o retirar `ADMIN` sí se admite.

**Vigencia.** Para cambiar solo los roles, enviar `{"accion":"Cambio","usuario":42,"roles":["ASESOR"]}` sin `desde`, `hasta` ni `soporte`. El servidor conserva los tres y los muestra en la comparación. No hace falta leerlos antes. Con cualquiera de los tres, la vigencia enviada reemplaza completa a la anterior.

**Invitación pendiente.** Se admite un solo rol por `SEG-DIRECTORIO`. Al sincronizar, el servidor revoca la invitación anterior y envía otra con el rol aprobado. Si la persona ya aceptó y no ha ingresado, se actualiza su membresía. Varios roles devuelven 409 `USUARIO_PENDIENTE_DE_VINCULO` y otorgar `ADMIN`, 409 `USUARIO_NO_HABILITADO`, hasta el primer ingreso. Si ingresa entre la solicitud y la sincronización, el cambio no se aplica y se solicita de nuevo.

**Usuario inactivo o bloqueado.** También se admite. Permite retirar `ADMIN` antes de reactivar la cuenta.

Sin política de roles configurada, la solicitud devuelve 503 `POLITICA_ROLES_NO_CONFIGURADA` en lugar de quedar aprobada sin poder aplicarse.

## DetalleUsuarioPage

### Expiración retroactiva y sincronización · #1070 #1071

Para retirar acceso con fecha pasada, solicitar un `Cambio` con el mismo usuario, roles en el mismo orden, inicio y condición de soporte. Enviar solo un fin anterior al vigente o el primer fin si era abierto. Incluir zona horaria y respetar el inicio. El servidor añade `expiracionRetroactiva: true` a la comparación de destino al preparar la solicitud. El cliente nunca envía esa marca. Revisar el fin y el corte de sesiones antes de la aprobación independiente.

El movimiento se aplica al sincronizar. La fecha pasada limita la vigencia y el corte se registra en el instante real de ejecución. Verificar el rechazo de la sesión anterior y del siguiente ingreso. Los roles, el soporte, el inicio y las agencias se conservan.

Si el periodo venció en cola, no reinterpretar la decisión ni reenviar la misma solicitud. Si sigue pendiente de decisión, rechazar o cancelar según autorización. Si se ejecutó y sigue sin aplicar, conservar la solicitud, su comprobante, la comparación y la bitácora para conciliación. Revisar la ficha actual y obtener una nueva aprobación si aún corresponde retirar el acceso.

La expiración retroactiva no asigna roles ni agencias. Por eso no vuelve a validar la matriz de agencias ni las incompatibilidades de la asignación existente. Mantiene la decisión directa e independiente, el nivel y los permisos de quien solicita, la versión del usuario, la jornada de caja, la conciliación y el último administrador.

Un rechazo definitivo se audita una vez y deja de reintentarse. `AplicadoUTC` permanece en NULL y la solicitud conserva su decisión. Los motivos son `VIGENCIA_AGOTADA`, `SOLICITUD_DESACTUALIZADA`, `CONTENIDO_ALTERADO`, `OBJETIVO_INVALIDO`, `AUTOGESTION_NO_PERMITIDA`, `DECISION_NO_DIRECTA` y `USUARIO_NO_ENCONTRADO`. Cualquier otro motivo se corrige o es temporal y se vuelve a intentar. En la bitácora `SEG_DIRECTORIO`, `definitivo` distingue ambos casos.

En `POST /api/v1/usuarios/directorio/sincronizar`, un 200 con `errores > 0` requiere revisar los movimientos y revocaciones. Mostrar y permitir copiar `X-Request-Id` también en ese caso. Vincular ejecuciones distintas con la entidad de sesión y el identificador de solicitud. La traza del lote se conserva en la auditoría de cada movimiento.

Enviar la cookie de sesión con el cliente habitual y conservar las protecciones de origen. La entidad se toma de la sesión. Nunca enviar IdEntidad, el identificador de WorkOS ni una contraseña. El identificador usuario es el entero institucional.

### Autorización del directorio y baja laboral

Usar [OpenAPI de SEG-I04](seg-i04.openapi.json), [usuarios](../contract/usuarios.json) y [E0-08](../contract/aprobaciones.json). El acceso global aquí siempre está limitado a la entidad autenticada. Se aplica la regla existente de `Actor.global_admin`, que exige ADMIN y excluye las combinaciones con CAJERO o ASESOR. Un rol adicional distinto de esos dos no concede permisos por sí solo.

| Acción | Condición de presentación y autorización |
|---|---|
| Consultar ficha | Función `usuarios.consultar`. Para leer `/{idUsuario}/acceso` se exige ADMIN y la función `usuarios.administrar` cuando el control de funciones está activo. |
| Proponer alta, cambio o baja | Administración de usuarios, ADMIN global y `seg:directorio:solicitar`. No ofrecer cambios ni bajas propias. |
| Aprobar o rechazar | E0-08, ADMIN global y `seg:directorio:aprobar` directo. Excluir solicitante y persona afectada. Un encargo por sí solo no habilita esta decisión. |
| Sincronizar manualmente | Administración de usuarios, ADMIN global y `seg:directorio:sincronizar` en sesión y al revalidar. Procesa la entidad completa. No es un requisito para presentar solicitudes. |
| Desbloquear | Administración de usuarios, ADMIN global y `seg:personal:desbloquear`. Solo para otra persona activa, sin baja, con bloqueo e identidad acreditada recientemente. |

En `DetalleUsuarioPage` y `useDirectorio`, reutilizar la comprobación de funciones y el cliente autenticado. Separar la visibilidad de solicitar, sincronizar y desbloquear. En la bandeja usar `puedeAprobar`, `puedeRechazar` y `puedeCancelar` del detalle actual, además de los requisitos de la acción. No comparar identificadores institucionales con identificadores externos. No enviar roles del operador, permisos, organización o entidad en la carga.

Si `GET /api/v1/usuarios/{idUsuario}/acceso` devuelve `baja` distinta de null, deshabilitar reactivación y desbloqueo. `PATCH /api/v1/usuarios/{idUsuario}` con `{"estado":"Activo"}` devuelve 409 `BAJA_PERSONAL_REGISTRADA` en ese caso. Una inactivación administrativa sin baja conserva sus validaciones habituales. Un fallo al consultar la ficha no acredita que la baja esté ausente.

Para 403, refrescar autorización sin reintentar automáticamente. Para 409 `VINCULO_CAMBIO`, revisar la identidad del solicitante. Ante un cambio de permisos la solicitud puede cancelarse y debe releerse. Mantener el código de soporte copiable del componente estándar, usando `traceId` o `X-Request-Id`. Las peticiones sucesivas se vinculan por `idSolicitud`.

Una decisión previa por encargo que aún esté pendiente de sincronización no se aplica con los nuevos criterios. Mostrar el procesamiento parcial, conservar la evidencia y solicitar revisión del caso. No generar otro movimiento automáticamente ni reinterpretar la decisión como directa.

### Solicitar un cambio

`POST /api/v1/usuarios/directorio/movimientos`

Para una baja enviar únicamente la acción y el identificador.

```json
{"accion":"Baja","usuario":42}
```

Para cambiar vigencia enviar el conjunto completo de roles, `soporte` y las fechas que deban conservarse. Una fecha omitida se guarda sin límite. Para cambiar solo roles, ver «Cambio de roles». Las fechas requieren zona horaria. Desde es inclusiva y hasta es exclusiva. Soporte temporal requiere ambos extremos y desde debe ser anterior a hasta.

```json
{"accion":"Cambio","usuario":42,"roles":["CAJERO"],"desde":"2026-12-01T00:00:00-05:00","hasta":"2026-12-28T00:00:00-05:00","soporte":false}
```

Si la interfaz pide el último día autorizado, convertir al inicio del día siguiente en la zona de la entidad. Precargar roles y fechas. Solo se acepta un fin pasado en la expiración retroactiva descrita arriba. Para una salida laboral inmediata usar Baja con aprobación independiente.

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

## ParametrosPage

Usar `GET /api/v1/usuarios/acceso/politica` con el rol ADMIN y acceso a la administración de usuarios. Es la política efectiva de la entidad en la fecha de Guayaquil. La ficha individual conserva los límites de 1002 hasta la primera configuración de cada clave.

| Campo de respuesta | Clave de la solicitud | Valores enteros | Inicial |
|---|---|---|---|
| intentos | SEG_INTENTOS_MAX | 1 a 3 | 3 |
| minutosBloqueo | SEG_BLOQUEO_MIN | 30 a 32767 | 30 |
| diasSinUso | SEG_DESUSO_DIAS | 1 a 90 | 90 |
| minutosInactividad | SES_INACTIVIDAD_MIN | 5 a 15 | 15 |

Validar enteros de 1 a 3 en el editor, inicializar con 3 si falta valor y mantener el mínimo de 30 minutos. Leer el umbral efectivo para los mensajes. No limitar el contador histórico. Corregir propuestas pendientes superiores a 3 antes de reenviar.

Panel de parámetros — consultar `GET /api/v1/parametros/{clave}` para ver el historial y las vigencias. Para proponer un cambio desde el panel usar `POST /api/v1/parametros/{clave}/valores` con `{"valor":"3","vigenciaDesde":"2026-12-29"}` para SEG_INTENTOS_MAX. Las cuatro claves devuelven 202. No duplicar la propuesta en la bandeja. El contrato modular está en [parámetros](../contract/parametros.json) y la consulta efectiva en [usuarios](../contract/usuarios.json).

Si el cliente utiliza directamente la bandeja, enviar una solicitud por clave mediante `POST /api/v1/aprobaciones`. Sustituir la fecha del ejemplo por la fecha local elegida, hoy o posterior y posterior al último inicio registrado. Enviar valor como cadena. Omitir agencia y fecha final.

```json
{
  "codigoTransaccion": "PAR-EDITAR",
  "tipoObjetivo": "Parametro",
  "idObjetivo": "SEG_INTENTOS_MAX",
  "contenido": {"valor": "3", "vigenciaDesde": "2026-12-29"}
}
```

HTTP 202 devuelve `idSolicitud`. Mostrar pendiente y conservar el valor vigente. Otra persona autorizada con `parametros:aprobar` consulta `GET /api/v1/aprobaciones/{idSolicitud}` y decide en la bandeja habitual. Para aprobar usa `POST /api/v1/aprobaciones/{idSolicitud}/aprobar` con `{}` o un comentario. Consultar de nuevo al entrar en vigor. Si el servidor devuelve 422, revisar rango y fechas. Una propuesta futura no modifica la política actual.

### Comparación Antes/Después en E0-08

[Contrato para políticas de acceso](seg-1069.openapi.json) · [Contrato de aprobaciones](../contract/aprobaciones.json). El esquema condicional de OpenAPI 3.1 está en la respuesta 200 de `GET /api/v1/aprobaciones/{idSolicitud}`. Se aplica a `PAR-EDITAR`, objetivo `Parametro`, para las cuatro claves de la tabla. El máximo de intentos aprobado en #1069 es tres. El ejemplo de cinco de la redacción inicial de #1071 quedó desactualizado.

1. Mostrar la clave o su etiqueta una vez en el encabezado. Usar el detalle congelado de la solicitud incluso si ya se ejecutó. Consultar el historial actual del panel por separado.
2. Tomar la fecha D de `despues.vigenciaDesde`. En `antes.valores` buscar la fila con `vigenciaDesde <= D` y fin nulo o `vigenciaHasta >= D`. Las fechas de parámetros son días de calendario inclusivos en formato AAAA-MM-DD. Evitar conversiones de zona horaria. Una fila programada para el futuro puede ser la aplicable en D.
3. Si no hay coincidencias, mostrar «Sin valor anterior vigente». Si hay varias o faltan datos obligatorios, informar que no se puede determinar el valor anterior y permitir revisar el historial sin elegir arbitrariamente.
4. Entregar al comparador únicamente valor, inicio y fin de cada lado. Leer el nuevo valor de `despues.valor`. Interpretar la ausencia de `despues.vigenciaHasta` como «Sin fecha límite» solo al presentar. Mostrar fechas aunque el valor sea igual y señalar únicamente diferencias reales. No duplicar la fila «Valores». Conservar la lista original en una sección de historial.
5. Una vez ejecutada, la programación cierra la fila solapada el día previo a D. No anticipar ese cierre en la columna Antes. La vigencia de acceso del usuario tiene reglas distintas de las fechas de estos parámetros.

Ejemplo para el historial incluido en OpenAPI

| Campo | Antes | Después |
|---|---|---|
| Valor | 3 | 2 |
| Vigente desde | 01/12/2026 | 30/12/2026 |
| Vigente hasta | 31/12/2026 | Sin fecha límite |

El panel requiere ADMIN para proponer. Respetar `puedeAprobar`, `puedeRechazar` y `puedeCancelar` del servidor. La decisión exige una persona independiente autorizada. No reenviar el objeto de comparación ni calcular HashContenido en el navegador. Con 403 o 404 retirar las acciones no disponibles. Con 409 por integridad detener la decisión y escalar. Ante un error mostrar y permitir copiar el código de soporte con el componente existente, usando `traceId` de Problem Details o `X-Request-Id`. Evitar registrar el contenido de la solicitud.

Referencias de revisión de #1071 y SEG-I04 · K-ACC-01, K-DAT-06, K-REG-02, K-REG-04, K-SEG-15. La prueba de contrato verifica la respuesta y su integridad. El funcionamiento visual y la recepción de eventos externos requieren evidencia independiente.

## Consulta y desbloqueo en DetalleUsuarioPage

`GET /api/v1/usuarios/{idUsuario}/acceso` devuelve la política individual y el estado del usuario. Ejemplo durante un bloqueo temporal.

```json
{
  "idUsuario": 7, "estado": "Activo", "vigenteDesde": null,
  "vigenteHasta": null, "baja": null, "soporteTemporal": false,
  "intentosFallidos": 3, "bloqueoHasta": "2026-12-29T17:30:00Z",
  "bloqueoTemporal": true, "identidadVerificada": false,
  "fueraDeVigencia": false, "inactivoPorDesuso": false,
  "politica": {"intentos": 3, "minutosBloqueo": 30, "diasSinUso": 90, "minutosInactividad": 15}
}
```

Mostrar las fechas en hora local. El inicio se incluye y el final se excluye. Un fin pasado impide ingresar tras aplicar el Cambio del directorio. Usar `bloqueoTemporal` para decidir si sigue bloqueado por intentos. El contador y la fecha del bloqueo anterior pueden persistir hasta el siguiente ingreso o intento. Mostrar por separado la baja, el estado administrativo, la vigencia y el desuso.

El titular se autentica con el flujo habitual de AuthKit después del bloqueo. El backend deniega el acceso y registra la autenticación válida durante cinco minutos. Refrescar la ficha. Solo habilitar la acción si hay bloqueo temporal e identidad verificada, para otro ADMIN global con `seg:personal:desbloquear`. La decisión definitiva la toma el servidor.

`POST /api/v1/usuarios/{idUsuario}/acceso/desbloquear` recibe únicamente `{"referencia":"CASO-123"}`. Usar de 4 a 60 letras ASCII, números, guion o guion bajo, con inicio alfanumérico. Evitar datos personales y secretos. No enviar un indicador de identidad verificada. HTTP 204 consume la evidencia y exige nuevo ingreso. Un 409 requiere actualizar la ficha y comprobar la evidencia. La operación no reactiva cuentas, cambia fechas ni recupera sesiones antiguas.

Mantener el MFA existente. Excepciones y factores por perfil siguen en #1068. El conteo automático de fallos reales de AuthKit requiere una fuente inequívoca habilitada. Para probar la ficha local usar el laboratorio SQL, sin añadir endpoints de simulación.

### Comparación de SEG-DIRECTORIO · #1070

Tras el 202 de `POST /api/v1/usuarios/directorio/movimientos`, conservar `idSolicitud`.
Abrir o recuperar el detalle con `GET /api/v1/aprobaciones/{idSolicitud}` antes de decidir.
Aplicar esta presentación solo a `codigoTransaccion=SEG-DIRECTORIO`.
Reutilizar las filas del comparador de #1071 con una clave por campo. Aquí los valores
son directos en `antes` y `despues`. No buscar `valores` ni consultar la ficha actual.

| Movimiento | Presentación |
|---|---|
| Alta | `antes.existe=false` significa cuenta nueva. Mostrar `persona` del detalle al decisor, con identificación enmascarada, agencia principal, agencias asignadas, rol, estado de invitación, vigencias y soporte. No guardar datos personales en almacenamiento del navegador. |
| Cambio | Comparar `roles` como conjunto, `estado`, `agencia`, `desde`, `hasta` y `soporte`. Mostrar también los roles sin cambios. Usar `idObjetivo` como referencia institucional. |
| Baja | Mostrar la foto anterior y el paso a Inactivo, sin roles y con revocación de agencias. `finInmediato=true` indica fin al ejecutar, incluso con `hasta=null`. El indicador de soporte conservado no habilita acceso. |

Comparar instantes con su zona y mostrar fecha y hora en America/Guayaquil.
Un inicio nulo indica ausencia de límite inferior y un fin nulo indica ausencia de límite superior, salvo baja.
Mostrar `false` como «No» y una lista vacía como «Sin roles». Una clave ausente en una foto histórica indica «Información histórica no disponible».

Usar por separado `puedeAprobar`, `puedeRechazar` y `puedeCancelar`. No habilitar aprobación con datos incompletos.
Ante HTTP 409 `COMPARACION_INCOMPLETA`, recargar el detalle y ofrecer únicamente rechazo o cancelación autorizados.
Si se necesita el cambio, presentar una nueva solicitud después de cerrar la anterior. No reintentar la decisión automáticamente.
Usar las rutas de [E0-08](../contract/aprobaciones.json) y el componente existente de código de soporte copiable
con `traceId` o `X-Request-Id`. No mostrar el contenido interno ni registrar el detalle en telemetría.
