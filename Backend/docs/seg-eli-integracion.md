# Integración de personal, cuentas y exportaciones

Los contratos OpenAPI 3.1 son recortes de la API de esta rama. Incluyen las cabeceras que añade el middleware, las referencias locales necesarias y los esquemas de error. Las rutas de esta guía parten de `/api/v1`. Usar el cliente HTTP existente con la cookie de sesión de AuthKit. No enviar la entidad elegida en el navegador para autorizar una operación. Al cambiar de sesión o entidad, descartar formularios, desafíos, contenido revelado y descargas pendientes de la vista anterior.

## Errores y código de soporte

- Leer el estado y el tipo de contenido antes de interpretar el cuerpo. Con `application/problem+json` utilizar `code` para decidir la acción y `traceId` como código de soporte. La cabecera de respuesta `X-Request-Id` contiene el mismo valor. En un éxito tomarlo de la cabecera. Si el navegador no expone la cabecera, usar el campo del error cuando esté disponible.
- Reutilizar el interceptor, el componente de error y la acción de copiar del proyecto. Copiar solo el identificador. Mostrar un mensaje seguro y omitir el código si no llegó ninguno. Evitar cuerpos crudos, trazas internas, códigos TOTP, comprobantes MFA y números completos en mensajes, analítica, URL o almacenamiento persistente.
- Cada petición tiene su propia traza. Si el cliente central envía `X-Request-Id`, usar un valor opaco de hasta 64 caracteres y respetar el devuelto. El identificador de solicitud E0-08 enlaza las distintas peticiones de aprobación. La marca de descarga identifica el archivo.
- Ante 400 o 422 corregir los campos. Ante 401 recuperar sesión por el flujo habitual. Ante 403 respetar la denegación y ocultar contenido sensible. Ante 404 o 409 refrescar el recurso y su estado. Ante 429 esperar antes de repetir. Ante 500 o 503 mostrar el código de soporte y evitar reenvíos automáticos de operaciones.

Ejemplo de error de revelación con identificador ficticio

```json
{"type":"about:blank","title":"Forbidden","status":403,"code":"MFA_INVALIDO","detail":"Verificación incorrecta.","traceId":"ejemplo-seg030"}
```

## #1069 · [OpenAPI de personal y parámetros](seg-1069.openapi.json)

1. Con `ADMIN` y acceso a `usuarios.administrar`, consultar `GET /usuarios/acceso/politica` y `GET /usuarios/{idUsuario}/acceso`. Usar `politica` de la ficha y `bloqueoTemporal` para decidir el estado. Conservar el contador real. Los intentos se configuran de 1 a 3, inicialmente 3. El bloqueo admite 30 a 32767 minutos, inicialmente 30.
2. Para editar como ADMIN consultar `GET /parametros/{clave}` y respetar `puedeEditar`. Usar `SEG_INTENTOS_MAX` o `SEG_BLOQUEO_MIN`. Enviar `POST /parametros/{clave}/valores` con `{"valor":"3","vigenciaDesde":"AAAA-MM-DD"}` para intentos. Sustituir la fecha por hoy en Guayaquil o una fecha futura. Omitir `idAgencia`. El 202 inicia PAR-EDITAR. Otro operador con `parametros:aprobar` decide en E0-08. Refrescar la política en la fecha efectiva.
3. Para desbloquear, el titular debe autenticarse después del bloqueo. Comprobar `identidadVerificada` y bloqueo activo. Solo otro ADMIN global con `seg:personal:desbloquear` puede enviar `POST /usuarios/{idUsuario}/acceso/desbloquear` con `{"referencia":"CASO-1234"}`. Tras 204 refrescar la ficha sin leer JSON. La evidencia de identidad dura cinco minutos. Ver [guía del módulo](seg-i04-frontend.md).

## #1083 · [OpenAPI de cuentas y comprobantes](seg-1083.openapi.json)

- Usar `idCuenta` para operar. Mostrar la máscara recibida en listados, detalle, movimientos y transacciones. No reconstruir el número ni usar la máscara como identificador. Conservar los comprobantes del servidor sin insertar información revelada.
- Ofrecer la acción solo con rol SUPERVISOR o CUMPLIMIENTO, permiso `cuentas-ver-numero`, funciones efectivas `cuentas.consultar` y `cuentas.verNumero` y alcance sobre la cuenta. El servidor vuelve a validar cada paso.
- Enviar `POST /cuentas/{idCuenta}/revelacion/desafio` sin cuerpo. Usar el componente TOTP existente. Mantener en memoria `idDesafio`, `comprobante` y `expiraEn`. Si faltan los datos del reto, detener el flujo. Respetar la caducidad de cinco minutos. Mantener AuthKit, MFA Required y Passkeys. Este reto usa TOTP y no requiere activar Radar ni crear otra autenticación.
- Enviar `POST /cuentas/{idCuenta}/revelacion` con `{"idDesafio":"…","comprobante":"…","codigo":"012345"}`. Sustituir los dos primeros campos por los recibidos y conservar el código como cadena de seis dígitos. Solo un 200 permite mostrar `numeroCuenta` para el `idCuenta` solicitado. Volver a la máscara al cerrar o navegar. Nunca compartir el reto entre cuentas.
- `400 DATOS_INVALIDOS` indica formato incorrecto. Ante `403 MFA_INVALIDO` descartar el intento y ofrecer un nuevo reto. Ante `403 SIN_PERMISO` retirar la acción. Ante `409 MFA_NO_CONFIGURADO` remitir al flujo existente de configuración. Ante `503 MFA_NO_DISPONIBLE` esperar. Un fallo de auditoría impide revelar el número.

## #1085 · [OpenAPI de exportaciones y E0-08](seg-1085.openapi.json)

Mantener el acceso al listado, las restricciones de agencia y `org-exportar` en las exportaciones generales. Para reportes comprobar también su permiso específico. Consultar en cada operación los filtros, formatos y roles. No habilitar rutas que no anuncie la API activa. Los topes por reporte siguen aplicando.

| Respuesta | Acción del cliente |
|---|---|
| 200 con CSV o PDF | Descargar el archivo entregado. Conservar la marca SEG del CSV o PDF. |
| 200 con JSON | Mostrar la consulta ordinaria si la ruta ofrece listado y descarga. |
| 202 con JSON | Guardar el idSolicitud en el estado de la vista y mostrar la decisión pendiente. No crear un archivo. |
| 429 EXPORTACION_FRECUENTE | Esperar. Evitar doble clic y reintentos automáticos. |

El umbral inicial es de 1000 filas inclusive, acumuladas por usuario y entidad durante 1440 minutos móviles entre formatos. La pausa inicial es un segundo. Los tres valores son configurables. Decidir por la respuesta del servidor, incluso para descargas pequeñas.

Ejemplo de respuesta 202

```json
{"idSolicitud":31,"estado":"Pendiente","requiereAprobacion":true}
```

La exportación inicia SEG-EXPORTAR automáticamente. El revisor independiente requiere `seg-exportar-aprobar`. Solo tras `Ejecutada` el solicitante puede repetir la petición original una vez dentro de los 30 minutos siguientes a la resolución. Mantener usuario, entidad, agencia, recurso, filtros, formato y contenido. Si cambian, puede resultar otra solicitud. Una entrega interrumpida puede consumir la autorización.

## Bandeja E0-08 compartida

Consultar `GET /aprobaciones/{idSolicitud}`. Respetar `puedeAprobar`, `puedeRechazar` y `puedeCancelar`. Nunca aprobar la propia solicitud ni duplicar la propuesta. Enviar `POST /aprobaciones/{idSolicitud}/aprobar` con `{}` o comentario, o `POST /aprobaciones/{idSolicitud}/rechazar` con `{"comentario":"Motivo de rechazo"}` de 1 a 300 caracteres. Refrescar el detalle. Pendiente y Aprobada requieren esperar. Ante rechazo, cancelación o fallo detener el flujo y mostrar el estado.

## Pruebas integradas antes del cierre

Comprobar el tercer fallo y el desbloqueo independiente, la denegación de un reto de otra entidad, el error MFA con código copiable, la auditoría con el mismo identificador y la exportación de 500 + 500 filas con revisor distinto. Probar también rechazo, consumo único y aislamiento de los acumulados.
