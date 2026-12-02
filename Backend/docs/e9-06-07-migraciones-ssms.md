# E9-06 y plan de E9-07 — migraciones y certificación

## SQL Server Management Studio

El despliegue se mantiene bloqueado hasta aplicar y verificar los tres archivos en el entorno correspondiente. Ejecutar antes en una copia aislada. Conservar respaldo y preservar históricos. No ejecutar los ejemplos en producción durante un ensayo.

1. **CooperativaDB**. Prevalidar que Credito.CreditoSolicitud existe con IdSolicitud bigint, Credito.CreditoGarante y Parametros.Parametro están instalados, y no hay una estructura de aprobación incompatible. Ejecutar [202612020900_e906_resolucion.up.sql](../migrations/cooperativa/202612020900_e906_resolucion.up.sql). Debe devolver IDs para las cuatro estructuras y longitud 3 para la columna date. Confirmar que el parámetro CRE_APROBACIONES_SOBRE_MAXIMO tiene valor global vigente 2 o un valor superior ya aprobado.
2. **SeguridadDB**. Confirmar Auditoria.TipoEvento, Auditoria.EventoDetalle y Auditoria.EventoDetalleArchivo. Ejecutar [202612012300_e906_expediente.up.sql](../migrations/seguridad/202612012300_e906_expediente.up.sql), seguido de [202612020901_e906_resolucion.up.sql](../migrations/seguridad/202612020901_e906_resolucion.up.sql). Los cuatro eventos deben quedar activos y transaccionales.
3. En cada editor usar la base explícita y ejecutar la prevalidación y el contenido completo del archivo en la misma conexión. Ejemplo para CooperativaDB:

```sql
SELECT DB_NAME() AS BaseDestino, OBJECT_ID(N'Credito.CreditoSolicitud',N'U') AS Solicitud;
EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'CooperativaDB';
```

Para SeguridadDB:

```sql
SELECT DB_NAME() AS BaseDestino, OBJECT_ID(N'Auditoria.TipoEvento',N'U') AS Catalogo;
EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'SeguridadDB';
```

### Validación posterior

```sql
-- CooperativaDB
SELECT p.Clave,p.Estado,v.Valor,v.VigenciaDesde,v.VigenciaHasta,v.Estado AS EstadoValor
FROM Parametros.Parametro p JOIN Parametros.ParametroValor v ON v.IdParametro=p.IdParametro
WHERE p.Clave='CRE_APROBACIONES_SOBRE_MAXIMO';
SELECT name,is_disabled FROM sys.triggers
WHERE object_id=OBJECT_ID(N'Credito.trg_E906_VotoInmutable',N'TR');
SELECT name,is_unique FROM sys.indexes
WHERE object_id IN (OBJECT_ID(N'Credito.CreditoAprobacion'), OBJECT_ID(N'Credito.CreditoPlanDocumento'));
```

```sql
-- SeguridadDB
SELECT CodigoEvento,Estado,EnTransaccion FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('CRE_EXPEDIENTE_CONSULTADO','CRE_DECISION','CRE_PLAN_GUARDADO','CRE_PLAN_DESCARGADO');
```

Los up son repetibles para el esquema previsto, conservan un valor de comité previo y abortan ante objetos incompatibles detectados. Las aprobaciones históricas conservan su esquema anterior. La tabla CreditoDocumento antigua apunta a IdCredito e IdDocumentacionPDF bigint. El nuevo vínculo predesembolso conserva las versiones por IdSolicitud y la clave real del ServicioDocumentos, sin modificar préstamos previos.

Para revertir, desplegar primero la versión anterior y drenar ambos relays. Verificar que las tablas no contienen votos, propuestas, referencias o reservas que conservar. Usar los down adjuntos en orden inverso. Si hay historial, preservar el esquema y el catálogo y revertir solo la aplicación. La definición de política del comité se conserva para evitar borrar configuraciones aprobadas.

### Coordinación con el almacén

Antes de llamar al almacén se confirma una reserva SQL con clave única. La transacción de decisión bloquea la solicitud, guarda y vuelve a leer el PDF con SHA-256, inserta la referencia y elimina la reserva junto con la decisión final. El registro conservado permite recuperar tras fallo o resultado incierto de commit. Ejecutar periódicamente desde Backend, con las conexiones al entorno autorizado:

```text
python -m app.modules.creditos.recuperar_planes
```

El recuperador toma el mismo bloqueo de solicitud y revalida si la clave quedó publicada antes de eliminar un PDF sin referencia. Trabaja sobre reservas de al menos quince minutos. No elimina versiones publicadas. Un fallo del almacén conserva la reserva para reintentar.

### Certificación

- Configurar en QA el permiso WorkOS efectivo cre-solicitar:aprobar del acceso de aprobación CRE-SOLICITAR, con rol APROBADOR_CREDITO, agencia autorizada, jerarquía E1-06 y tramos aprobados de E9-01. La entrada del catálogo de aplicación no concede el permiso. Añadir cre-ver-financiero solo a los usuarios autorizados para esas cifras.
- Sembrar solicitudes sintéticas y validar 403 de creador, deudor y garante, 403 NIVEL_INSUFICIENTE, comité de dos, voto duplicado, rechazo, concurrencia por una misma fila, reducción y confirmación. La confirmación registra la referencia UUID a la aceptación externa del cliente que custodia el asesor; no sustituye el proceso de firma ni autentica a un cliente vía WorkOS.
- Probar almacén indisponible, fallo SQL después del almacenamiento, repetición de la recuperación y comparación del SHA-256 de cada versión. Certificar los tiempos de bloqueo con dos conexiones reales. Verificar el PDF obligatorio también en la aprobación automática de E9-04.
- E9-07 continúa con las plantillas institucionales de pagaré y contrato, registro de firma, copias firmadas y fuentes autorizadas de garantía/seguro para requisitos de desembolso. El plan inicial, su conservación por versión y descarga autorizada se entregan junto a E9-06 por dependencia de la aprobación.
