# SEG-032 · #1085

## Contrato de descarga

Se mantienen filtros, permisos y límites máximos de cada ruta. Tratar primero el estado HTTP. Un 200 descarga el archivo. Un 202 devuelve JSON sin archivo ni caché.

```json
{"idSolicitud":31,"estado":"Pendiente","requiereAprobacion":true}
```

Consultar `GET /api/v1/aprobaciones/{idSolicitud}`. Mostrar la decisión de E0-08. Mientras esté Pendiente o Aprobada no hay descarga. El revisor necesita `seg-exportar-aprobar` y no puede ser el solicitante. Usar los POST existentes terminados en `/aprobar` o `/rechazar`. Ante rechazo o cancelación detener el flujo y no reintentar automáticamente.

### Bitácora de auditoría · integración de frontend

[OpenAPI de #1085](seg-1085.openapi.json). Prefijo `/api/v1`. Mantener sesión y protección CSRF del cliente existente. Se requieren ADMIN o AUDITOR, matriz y `org-exportar` en cada operación.

1. Enviar filtros y formato a `POST /auditoria/eventos/exportacion` solo al iniciar una exportación nueva. Ante 202 guardar el id en el seguimiento del usuario y entidad actuales. Cerrar el diálogo solo cierra el seguimiento.
2. Tras recargar o volver a iniciar sesión, recuperar las solicitudes por `GET /aprobaciones?bandeja=mias&page=1&pageSize=100`. Paginar, filtrar por `SEG-EXPORTAR` y comprobar en el detalle que `despues.recurso` sea `bitacora-auditoria`. Mostrar formato y filas para elegir la solicitud. Evitar almacenar contenido o filtros en el navegador.
3. Cuando E0-08 indique Ejecutada, consultar `GET /auditoria/eventos/exportacion/{idSolicitud}`. Devuelve `idSolicitud`, `estado` y `venceEn` en UTC o null. Solo `disponible` habilita descargar. Para `consumida` o `vencida` cerrar el seguimiento. Para `incompatible` revisar contexto, recurso y resolución. Para `contenido_no_reproducible` informar que falta el corte o cambió el contenido. Ofrecer iniciar otra solicitud con confirmación explícita.
4. Al pulsar descargar, deshabilitar el botón y llamar una vez a `POST /auditoria/eventos/exportacion/{idSolicitud}/descarga` sin cuerpo ni parámetros. Guardar el binario 200 según Content-Type y Content-Disposition. Ante fallo de red o 409 volver a consultar el estado antes de reintentar. La entrega se contabiliza al confirmar la transacción, incluso si la conexión luego se interrumpe.
5. Ante 401 renovar sesión, 403 revisar permisos, 404 retirar la referencia inaccesible y 429 esperar. Ante alteración de integridad detener la descarga y escalar. Usar el componente de soporte para mostrar y copiar `traceId` de Problem Details o `X-Request-Id` de la respuesta, sin imprimir cuerpos ni datos personales. Cada petición tiene su traza. Relacionar peticiones por idSolicitud.

El plazo de 30 minutos corre desde la resolución. Seguridad.SolicitudAprobacion conserva en Contenido los identificadores ordenados y el rango bajo HashContenido. El servidor vuelve a leer exclusivamente esos eventos bajo RLS y verifica la huella del contenido exportable antes de entregar. La marca de entrega y la hora de generación pueden variar. Los eventos posteriores quedan fuera. No se puede inferir el corte de solicitudes anteriores que carecen de él. No hay migración nueva.

### Otras rutas

Para usuarios y directorio, agencias, clientes, historial de parámetros, aprobaciones, reportes y libros diario y mayor, mantener el reintento original con datos idénticos tras Ejecutada. El control común acumula CSV y PDF entre recursos. La recuperación por id de esta versión corresponde exclusivamente a bitácora. Los comprobantes individuales quedan fuera del flujo masivo.

## Operación

- `EXPORTACION_UMBRAL` vale 1000 por defecto, inclusive. `EXPORTACION_VENTANA_MINUTOS` vale 1440. El intervalo mínimo configurable entre descargas ordinarias es `EXPORTACION_PAUSA_SEGUNDOS` (1 segundo por defecto). Un 429 exige esperar. El acumulado móvil de SeguridadDB combina formatos y listados por entidad y usuario. El bloqueo transaccional de SQL Server es compartido entre instancias. Los procesos automáticos deben conservar una identidad interna y organización válidas en el mismo circuito.
- Para descargas masivas, el último registro CSV de una celda y el subtítulo PDF contienen `SEG-<identificador>`. TIB-SIM-1 mantiene sus bytes y SHA-256. Conservar su cabecera `X-Export-Trace`. El identificador enlaza con SEG_EXPORT_ENTREGA en la bitácora.
- Se presupone la configuración de SeguridadDB por entidad de #1085 ya instalada. El relevo de E0-08 registra SEG_EXPORT_APROBADA y SEG_EXPORT_RECHAZADA. AUD_EVALUAR_ALERTAS agrupa por usuario decisor y hora. La solicitud identifica al exportador. La reversión desactiva las reglas y la operación, preservando evidencia.

## Referencias

SEG-L3 #2172 · SEG-032 · ASVS 5.0 L3 2.3.5, 2.4.1, 2.4.2, 15.4.1, 15.4.2 · K-SEG-15 · K-SEG-16 · K-DES-07 · K-FRA-10 · K-REG-02 · PCI DSS 7 y 10 · SEPS 2026-0157 arts. 2 y 7.14 según alcance y transición · LOPDP arts. 37 y 39 · K-DAT-06 · K-REG-04 · K-REG-05 · K-REG-09.

Evidencia parcial de autorización, integridad, minimización y registro. PCI DSS aplica según alcance del entorno. La verificación de ISO 27001 e ISO 22301 requiere copias autorizadas y queda pendiente. No se certifica cumplimiento integral.

Concurrencia, acumulado entre formatos, resolución con nuevos eventos, aislamiento y reversión en la prueba SQL. Estados, integridad y permisos en `test_auditoria_consulta.py`. Pruebas en `test_seg_i07_sql_local.py`, `test_exportacion_libros.py` y `test_aprobaciones_identidad.py`.
