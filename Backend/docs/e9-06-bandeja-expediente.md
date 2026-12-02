# E9-06 #30 — Bandeja y expediente para revisión

## Alcance de esta entrega

El endpoint GET /api/v1/creditos/solicitudes/{idSolicitud}/expediente-aprobacion devuelve importes y capacidad de la evaluación, las instantáneas de situación y buró vinculadas, garantes e historial de estados de la solicitud. La consulta requiere APROBADOR_CREDITO y agencia activa asignada. Usa el nivel vigente de E1-06 y los tramos configurados de E9-01. Excluye creador, titular y garantes de la revisión. El buró exige consentimiento coincidente y vigente en el sentido de no haber sido revocado o reemplazado. La proyección enmascara cifras financieras, ingresos de garantes y datos de buró si falta el permiso efectivo cre-ver-financiero. La respuesta no incluye documentos de identidad, datos de contacto ni el reporte bruto. El acceso guarda CRE_EXPEDIENTE_CONSULTADO en el outbox junto con el Trace ID y responde con Cache-Control: no-store.

E9-01 aporta la política vigente, E9-04 los datos de solicitud y evaluación y E9-05 la relación de garantes. E0-08 aporta el relay y los mecanismos institucionales de segregación a reutilizar para las decisiones. #603 ya integra plan_pdf.guardar_plan_pdf y el almacenamiento cifrado compartido.

## SQL pendiente de este borrador

En SSMS, confirmar visualmente que la conexión apunta a SeguridadDB en el entorno correspondiente. Prevalidar mediante SELECT DB_NAME() y OBJECT_ID(N'Auditoria.TipoEvento',N'U'). En el mismo editor y conexión ejecutar:

```sql
EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'SeguridadDB';
```

Debajo, ejecutar el archivo completo [202612012300_e906_expediente.up.sql](../migrations/seguridad/202612012300_e906_expediente.up.sql). Su consulta final debe devolver exactamente CRE_EXPEDIENTE_CONSULTADO, creditos, Sensible, 1, A. El archivo requiere permisos de lectura e inserción en el catálogo. El [down](../migrations/seguridad/202612012300_e906_expediente.down.sql) requiere retirar primero el código emisor y comprobar que no hay pendientes para el evento en CooperativaDB. Si existe historial, conservar el catálogo. No se aplicó la migración compartida.

## Cierre contractual pendiente

- En CooperativaDB se confirmó ausencia de Credito.CreditoAprobacion y Credito.CreditoPlan. La solicitud vigente tiene FechaResolucion, sin una columna separada de inicio de vigencia. Falta diseñar y certificar persistencia de votos, decisiones y confirmaciones con los estados compatibles y el registro institucional CRE_DECISION.
- Falta POST de resolución y confirmación de cambios por asesor y cliente, incluyendo exclusiones por identidad y agencia, nivel insuficiente, comité con el parámetro vigente, recálculo, transacciones y control de duplicados y concurrencia.
- El PDF existente necesita vínculo SQL versionado y compensación del almacenamiento si SQL revierte. E9-07 exige ese vínculo dentro de la aprobación, incluida la automática. En E9-04, registro_solicitud.evaluar todavía tiene una vía preexistente a APROBADA. La bandeja de este borrador no cambia estados ni activa esa vía.
- La bandeja inicial cubre tramos configurados. El tramo por encima de un máximo finito, la cantidad de aprobadores y los votos independientes quedan con el flujo de decisiones.
- La verificación llegó al esquema real con SELECT y a pruebas controladas. Queda pendiente certificar con SQL y WorkOS en QA y con el almacén documental autorizado. Integrar backend antes que frontend. Mantener en borrador hasta completar el contrato y ordenar las migraciones antes del despliegue.
