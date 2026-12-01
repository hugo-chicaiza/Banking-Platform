# E9-07 · Plan de amortización en PDF

El componente `creditos.plan_pdf` recibe la versión y las filas calculadas por CRE-02. Conserva el calendario y los importes `Decimal` de la simulación acordada y usa el generador E0-18 para el PDF institucional con paginación. El cuerpo contiene el identificador interno de solicitud, versión, fecha del plan y rubros. El título y los metadatos no incluyen identificación civil ni montos.

`guardar_plan_pdf` genera y almacena un PDF nuevo con el servicio de documentos compartido. El contenido se cifra en reposo con AES-256-GCM. La referencia devuelve una clave UUID y un hash SHA-256. Volver a generar un plan escribe una clave distinta y conserva los bytes anteriores. `leer_plan_pdf` exige el hash binario de 32 bytes de la referencia SQL autorizada. El servicio compartido bloquea los documentos que dejaron de estar limpios. El lector verifica además el MIME y el hash de los bytes descifrados.

## Integración pendiente

- E9-06 debe invocar el guardado en ambas vías de aprobación, después de bloquear y autorizar la solicitud y antes de confirmar su estado. Si el almacenamiento falla, la aprobación debe revertir. Mantener el UUID para compensar con `ServicioDocumentos.eliminar` si la transacción SQL no confirma. La eliminación compensatoria solo corresponde al objeto nuevo y la limpieza de huérfanos debe filtrar por origen.
- El registro de crédito será responsable de asociar clave, versión y SHA-256 (convertir el hexadecimal de la referencia mediante `bytes.fromhex`), mantener una sola versión vigente y conservar las referencias reemplazadas. Hace falta conciliar el modelo oficial de solicitud y plan antes de preparar el DDL. Para el reintento de la aprobación, resolver primero la versión ya confirmada bajo el mismo bloqueo.
- El endpoint debe resolver documento, solicitud y agencia en una consulta autorizada, y solo entonces llamar al lector con el hash de ese registro. Reutilizar la respuesta de adjunto con `nosniff` y `no-store`, y auditar con Trace ID sin registrar datos financieros, el hash ni la clave de almacenamiento.
- Quedan pendientes el pagaré, el contrato, la carga de copias firmadas, los requisitos de desembolso, el flujo frontend y las pruebas integrales con SQL, MongoDB y WorkOS.
