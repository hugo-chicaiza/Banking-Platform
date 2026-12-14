# E7-15 · Recepción y aplicación de lotes

[E7-15 #410](https://github.com/hugo-chicaiza/Banking-Platform/issues/410) depende de E7-14. La fase 4 reutiliza el lote, las líneas, los efectos, el historial y los trabajos interbancarios. El registro de decisiones y la recuperación de una aprobación corresponden a E0-08. La asignación y devolución manual del tránsito y su conciliación nocturna corresponden a la fase 5.

## Archivo simulado y consulta

`POST /interbancarias/recibidas/lotes` recibe un multipart con un solo campo `archivo`, extensión `.csv` y tipo de parte `text/csv`. El formato simulado `TIB-REC-SIM-1` usa UTF-8, acepta BOM, requiere coma como delimitador y el encabezado exacto:

```csv
cuenta_destino,monto,ordenante,referencia
0012345,12.40,Ordenante de prueba,REF-01
```

La cuenta tiene entre 5 y 20 dígitos y conserva los ceros iniciales. El monto es positivo y tiene dos decimales. El ordenante es texto imprimible de hasta 150 unidades UTF-16. La referencia tiene entre 1 y 80 caracteres ASCII alfanuméricos o `_.:/-` y se normaliza a mayúsculas. La numeración en errores corresponde al registro después del encabezado. El API calcula cantidad y total de todos los registros admitidos por el formato, y distingue en la vista previa los registros que se rechazan por referencia duplicada. Un archivo con errores de estructura, codificación o valores se rechaza completo.

Los parámetros sensibles E0-09 `TIB_ARCHIVO_MAX_BYTES` y `TIB_ARCHIVO_MAX_LINEAS` admiten reducciones por agencia. Sus topes y valores iniciales son 1.048.576 bytes y 5.000 registros, los indicados en #410. La recepción rechaza extensiones y tipos no permitidos antes de consumir los datos de la parte. El servidor usa el tamaño declarado para el rechazo anticipado del multipart y aplica límites reales durante la lectura aun si falta `Content-Length`. La envoltura multipart dispone de hasta 16 KiB adicionales al tamaño permitido del archivo.

`POST /interbancarias/recibidas` recibe una línea por JSON y genera un CSV equivalente. Ambas rutas devuelven 202 y requieren `Idempotency-Key`. Se guardan los bytes originales del archivo multipart y su SHA-256, o los bytes canónicos del registro individual. Un reintento autenticado con misma clave, identidad, agencia y bytes obtiene el ID original. La huella única por organización impide volver a ingresar los mismos bytes con otra clave. Otra codificación o un archivo diferente tampoco permite repetir el crédito, pues la referencia se reserva por organización y formato simulado aun antes de la aprobación. Las referencias repetidas dentro del archivo o activas en otro lote quedan rechazadas por línea. Si todas se rechazan, el lote no genera solicitud.

El frontend podrá consultar `GET /interbancarias/recibidas/lotes/{idLote}` y `GET /interbancarias/recibidas?idLote=…&desdeId=…`. Las respuestas incluyen resultado por línea, totales, hash y progreso de E0-08 sin divulgar número de cuenta, ordenante ni referencia. El contenido congelado enviado a SeguridadDB contiene huellas y configuración, sin los datos de las líneas. [OpenAPI](../contract/interbancarias.json).

## Decisión y aplicación

La carga registra validación y un trabajo durable de publicación en la misma transacción de CooperativaDB. E0-08 correlaciona de forma idempotente la solicitud `TIB-LOTE`, identifica a quien solicita y a quien aprueba por separado y revalida sus capacidades y agencia. Aprobar no puede cambiar la composición del lote. Una huella de las líneas normalizadas y de la prevalidación se compara antes de publicar y de aplicar. Una denegación o cancelación confirmadas cierran el lote sin asientos y liberan sus referencias pendientes. Los fallos técnicos conservan el estado y la evidencia de revisión.

La fecha y el día contable se resuelven durante la aplicación. Se bloquean y revalidan las cuentas de la agencia con el núcleo existente. Una cuenta bloqueada puede recibir cuando cumple las demás reglas. Cerradas, anuladas, inexistentes y cuentas fuera del ámbito operativo se clasifican en tránsito. Un problema de contabilidad o de infraestructura revierte el lote, sin clasificar la línea como tránsito por ese fallo.

- **I04** registra crédito mediante E7-01 y AC-01 por el canal institucional `SIS`. La plantilla debe acreditar CAPITAL por el principal.
- **I05** registra un asiento de tránsito de AC-01 con la plantilla de cuentas fijas y el catálogo SIS de un tipo que no afecta saldo de cuenta. El efecto queda ligado a la línea aun cuando no existe transacción de cliente.
- El crédito, los asientos, los efectos, los estados, el historial y el comprobante E0-08 confirman en CooperativaDB juntos. Si SeguridadDB pierde la respuesta, el comprobante permite cerrar la solicitud sin volver a acreditar.
- La bandera `FUNCION_INTERBANCARIA_RECEPCION` bloquea nuevas cargas mientras está apagada. Las aprobaciones durables conservan la configuración de códigos capturada al presentar. El recuperador no depende de la bandera ni de los límites de archivo. Para contabilizar, los catálogos y plantillas todavía deben admitir un efecto contable válido. Tras agotar intentos, la solicitud sigue identificable para la gestión administrativa de E0-08.

## Permisos candidatos

| Permiso efectivo | Operaciones | Roles candidatos |
| --- | --- | --- |
| `tib-recibidas-preparar` | Recibir archivo o registro individual y consultar líneas/lotes de la agencia asignada. | `CONTADOR` o `SUPERVISOR` designado para la operación. |
| `tib-recibidas:aprobar` | Consultar lotes de la agencia asignada y decidir solicitudes `TIB-LOTE` en E0-08. | Aprobador independiente designado por la institución. |

Los roles de preparación son candidatos basados en roles ya conocidos por el backend. WorkOS debe acreditar la concesión efectiva de cada capacidad y SeguridadDB la agencia. ADMIN no obtiene acceso implícito ni sustituye el permiso. La aprobación propia está prohibida por sujeto e identidad interna.

## Migraciones en laboratorio

1. Aplicar previamente las fases 1–3.
2. **CooperativaDB** · `202612121570_interbancarias_recepcion.up.sql`. Extiende tablas compartidas, congela evidencia, agrega unicidad por archivo y por referencia activa, y registra límites E0-09. Conserva el valor de la bandera.
3. **SeguridadDB** · `202612121580_interbancarias_recepcion.up.sql`. Registra la operación E0-08 y referencia los slugs candidatos.
4. Ejecutar los verificadores de [CooperativaDB](../scripts/sql/verificacion/e7_interbancarias_cooperativa.sql) y [SeguridadDB](../scripts/sql/verificacion/e7_interbancarias_seguridad.sql).
5. La reversión vacía sigue el orden inverso. Los scripts `down` protegen solicitudes, archivos, resultados financieros, historial y parametrización aprobada.

## Matriz de aceptación

| Criterio | Evidencia de esta fase |
| --- | --- |
| M7 AC 35 · Crédito a elegibles y tránsito de cerradas | Aplicación I04/I05 con revalidación de cuenta y evidencia por línea. |
| M7 AC 36 · Referencia ya aplicada | Línea rechazada y unicidad de referencia activa; la huella del archivo aplica una protección adicional. |
| M7 AC 37 · Formato o tamaño inválido | Límites declarados y efectivos, extensión, tipo, UTF-8, encabezado y contenido. |
| Conciliación nocturna del auxiliar de tránsito | Fase 5, junto con asignación y devolución. El auxiliar institucional y las plantillas I04–I06 requieren aprobación. |

Pendientes de habilitación: convenio y formato de red, mapeo del catálogo SIS, contrapartida y auxiliar de tránsito, plantillas I04 e I05, permisos efectivos y umbral operativo de duración de bloqueos con carga representativa.

## Volumen y bloqueo

El ensayo local aplicó 5.000 créditos I04 sobre una cuenta sintética y comprobó 5.000 efectos de ingreso, con un solo commit. La preparación tomó 4,92 s y la aprobación con aplicación tomó 578,71 s (9 min 39 s). Es una medición de laboratorio del flujo completo de aprobación y aplicación. AC-01 conserva su bloqueo de contabilización hasta el commit. Otras operaciones que necesiten ese recurso pueden esperar o agotar su tiempo de bloqueo mientras se aplica el lote. El volumen máximo queda pendiente de certificación operativa.

Para revisión operativa quedan dos alternativas que conservan la atomicidad. La primera es certificar un máximo operativo menor por agencia en E0-09 y procesar los lotes en una ventana acordada. La segunda es reducir viajes a SQL en el núcleo y AC-01 mediante una ejecución por conjunto que preserve las reglas, el asiento por línea y el comprobante E0-08. La fase 4 conserva el máximo técnico y la transacción única.
