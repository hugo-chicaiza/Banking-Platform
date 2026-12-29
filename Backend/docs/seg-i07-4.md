# SEG-032 · #1085

## Contrato de descarga

Se mantienen filtros, permisos y límites máximos de cada ruta. Tratar primero el estado HTTP. Un 200 descarga el archivo. Un 202 devuelve JSON sin archivo ni caché.

```json
{"idSolicitud":31,"estado":"Pendiente","requiereAprobacion":true}
```

Consultar `GET /api/v1/aprobaciones/{idSolicitud}`. Mostrar la decisión de E0-08. Mientras esté Pendiente o Aprobada no hay descarga. El revisor necesita `seg-exportar-aprobar` y no puede ser el solicitante. Usar los POST existentes terminados en `/aprobar` o `/rechazar`. Ante rechazo o cancelación detener el flujo y no reintentar automáticamente.

Con estado Ejecutada, el solicitante repite la petición original dentro de 30 minutos desde la decisión. El servidor vuelve a comprobar el acceso. Cambiar contenido, entidad, usuario, agencia, formato o recurso invalida la coincidencia. El permiso se consume una vez. La reserva antes de responder puede contabilizar una descarga interrumpida.

## Operación

- `EXPORTACION_UMBRAL` vale 1000 por defecto, inclusive. `EXPORTACION_VENTANA_MINUTOS` vale 1440. El intervalo mínimo configurable entre descargas ordinarias es `EXPORTACION_PAUSA_SEGUNDOS` (1 segundo por defecto). Un 429 exige esperar. El acumulado móvil de SeguridadDB combina formatos y listados por entidad y usuario. El bloqueo transaccional de SQL Server es compartido entre instancias. Los procesos automáticos deben conservar una identidad interna y organización válidas en el mismo circuito.
- Para descargas masivas, el último registro CSV de una celda y el subtítulo PDF contienen `SEG-<identificador>`. TIB-SIM-1 mantiene sus bytes y SHA-256. Conservar su cabecera `X-Export-Trace`. El identificador enlaza con SEG_EXPORT_ENTREGA en la bitácora.
- Aplicar la migración de SeguridadDB por entidad antes de habilitar esta versión. El relevo de E0-08 registra SEG_EXPORT_APROBADA y SEG_EXPORT_RECHAZADA. AUD_EVALUAR_ALERTAS agrupa por usuario decisor y hora. La solicitud identifica al exportador. La reversión desactiva las reglas y la operación, preservando evidencia.

## Referencias

SEG-L3 #2172 · SEG-032 · ASVS 5.0 L3 2.3.5, 2.4.1, 2.4.2, 15.4.1, 15.4.2 · K-SEG-15 · K-SEG-16 · K-DES-07 · K-FRA-10 · K-REG-02 · PCI DSS 7 y 10 · SEPS-2023-009 art. 5 lit. n · LOPDP.

Pruebas en `test_seg_i07_sql_local.py`, `test_exportacion_libros.py` y `test_aprobaciones_identidad.py`.
