# Sesión WorkOS y peticiones HTTP

Abrir el frontend QA en un perfil por identidad y navegar a /api/v1/auth/login?return_to=/. Completar AuthKit con el titular QA. Desde el mismo origen del frontend o su proxy QA, abrir la consola y pegar el helper. Conserva la cookie de la sesión en el navegador y muestra solo estado y correlación.

```javascript
async function qa(method, path, body, trace) {
  const qaOrigin = new URL(prompt("URL autorizada del frontend QA")).origin;
  if (location.origin !== qaOrigin || !path.startsWith("/api/v1/")) {
    throw new Error("Origen QA incorrecto");
  }
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (trace !== undefined) headers["X-Request-Id"] = trace;
  const response = await fetch(path, {
    method, credentials: "same-origin", headers,
    body: body === undefined ? undefined : JSON.stringify(body)
  });
  console.log(response.status, response.headers.get("X-Request-Id"));
  return response;
}

async function miSesion() {
  const r = await qa("GET", "/api/v1/auth/me");
  if (!r.ok) throw new Error("Sesión QA no válida");
  const { idUsuario, roles, permisos, idAgencia } = await r.json();
  return { idUsuario, roles, permisos, idAgencia };
}
await qa("POST", "/api/v1/auth/agencia-activa", {idAgencia: "002"});
await miSesion();
```

Identidad 36: agencia 002, rol ASESOR; identidad 33: agencia 002, rol SUPERVISOR y permiso cuentas:aprobar. Cotejar el idUsuario con el ID interno mediante SQL. Si la identidad para autoaprobación carece de alguna de las dos capacidades, dejar ese caso pendiente.

Ejecutar cada bloque en el perfil indicado y después de confirmar el origen. Sustituir los ceros por IDs reales de las fixtures QA. Descargar el PDF desde la pestaña autenticada en la ruta GET indicada.

```javascript
// E6-01, ASESOR
const idCliente = 0, idSubProducto = 0;
const apertura = await qa("POST", "/api/v1/cuentas", {idCliente, idSubProducto});
if (apertura.status !== 201) throw new Error("Apertura rechazada");
const {idCuenta} = await apertura.json();
console.log(idCuenta); // ID interno de fixture
await qa("GET", "/api/v1/cuentas/" + idCuenta + "/formulario-apertura");
await qa("POST", "/api/v1/cuentas/" + idCuenta + "/anulacion", {
  motivo: "Certificación QA E6-01"
});
```

Para el caso de rollback usar el ID de una segunda cuenta pendiente y pasar como cuarto argumento de qa el UUID configurado en el trigger. Verificar que el encabezado de respuesta conserva ese valor.

```javascript
// E6-06, ASESOR
const cuentaJuvenil = 0, destinoAdmitido = 0;
const destinos = await qa("GET", "/api/v1/cuentas/" + cuentaJuvenil + "/subproductos-destino");
console.log(await destinos.json()); // Fixture QA. Comprobar que aparece el destino.
const solicitud = await qa("POST", "/api/v1/cuentas/" + cuentaJuvenil + "/subproducto", {
  idSubProducto: destinoAdmitido
});
if (solicitud.status !== 202) throw new Error("Solicitud rechazada");
console.log((await solicitud.json()).idSolicitud);
```

```javascript
// Ejecutar primero con el mismo solicitante QA de doble permiso SOLO en el caso negativo.
// En el caso positivo, ejecutar en la sesión SUPERVISOR 33.
const idSolicitud = 0;
const decision = await qa("POST", "/api/v1/aprobaciones/" + idSolicitud + "/aprobar", {
  comentario: "Certificación QA E6-06"
});
if (!decision.ok) console.log((await decision.json()).code);
```
