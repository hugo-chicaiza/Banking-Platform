# E9: registro de migraciones confirmadas por el operador

**Confirmacion recibida:** 7 de diciembre de 2026, America/Guayaquil. La fecha y hora exactas de ejecucion de cada bloque no fueron indicadas.

## Clasificacion de la evidencia

El operador informo que ejecuto manualmente por SSMS los 15 bloques listados en `CooperativaDB` y `SeguridadDB`. Se conserva como **ejecucion reportada por el operador**. No se recibieron salidas de consultas posteriores, capturas ni evidencia de una verificacion independiente de Azure SQL. Por ello, este registro no certifica por si solo que todos los objetos quedaron aplicados ni que los flujos estan operativos.

**No volver a ejecutar estos 15 bloques.** El SQL se conserva en [e9-migraciones-pendientes-ssms.md](e9-migraciones-pendientes-ssms.md) para trazabilidad, con encabezado de no reejecucion y sus diagnosticos de solo lectura. Este registro esta separado de las ocho migraciones del 1-dic, que tienen evidencia de verificacion de solo lectura.

## 15 bloques reportados como ejecutados, en el orden del paquete

| # | Base | Migracion | Alcance |
|---:|---|---|---|
| 1 | CooperativaDB | `202612031700_e908_credito` | Esquema de credito y evento de credito |
| 2 | CooperativaDB | `202612031710_e908_plan_estructurado` | Plan de amortizacion estructurado |
| 3 | CooperativaDB | `202612031720_e907_validacion_evidencia` | Datos de validacion de evidencias |
| 4 | CooperativaDB | `202612031730_e908_reverso` | Estado de reverso de cuota/desembolso |
| 5 | SeguridadDB | `202612031731_e908_reverso` | Catalogo/evento de auditoria de reverso |
| 6 | CooperativaDB | `202612031740_e908_reconstruccion_historica` | Reconstruccion de creditos historicos |
| 7 | CooperativaDB | `202612031750_e907_consentimiento_seguro` | Consentimiento de seguro por solicitud |
| 8 | CooperativaDB | `202612031751_e907_consentimiento_plan` | Consentimiento asociado a version de plan |
| 9 | CooperativaDB | `202612031800_e909_pagos` | Persistencia de pagos e integracion contable E9-09 |
| 10 | SeguridadDB | `202612031801_e909_pagos` | Eventos de auditoria E9-09 |
| 11 | SeguridadDB | `202612041000_e911_cuotas_vencidas` | Evento y tareas E9-11 registradas inactivas |
| 12 | CooperativaDB | `202612041001_e911_mora_idempotencia` | Indice para idempotencia de mora diaria |
| 13 | CooperativaDB | `202612071000_e908_historico_vinculos` | Correccion #663: vinculo historico por `IdCredito` |
| 14 | CooperativaDB | `202612071010_e909_estados_reverso` | Snapshots de estado para reverso exacto de pago |
| 15 | SeguridadDB | `202612071011_e909_certificado_cancelacion` | Evento de auditoria de certificado de cancelacion |

## Dependencias y controles para una verificacion posterior

El orden global es el del paquete SSMS. Como el operador ya reporto su ejecucion, las acciones futuras son de **lectura y diagnostico solamente**; esta tabla no instruye repetir DDL.

| Bloques | Relacion / control de verificacion |
|---|---|
| 1-4 | CooperativaDB: el esquema base precede las tablas y constraints de plan y reverso. Verificar cada objeto y constraint por separado. |
| 5 | SeguridadDB: verificar el evento de reverso sin modificar el catalogo compartido. |
| 6 | Reconstruccion historica: revisar resultados y cardinalidad contra `IdSolicitud`/`IdCredito`; no inferir ni crear asientos. Hallazgos contables requieren conciliacion con el mayor y revision de Ronald/Contabilidad. |
| 7-8 | Requieren las entidades/versiones base de E9-07/E9-08. Verificar FK, unicidad y version del consentimiento. |
| 9-10 | Esquema de pago en CooperativaDB y su auditoria en SeguridadDB. Ronald mantiene E9-08/E9-09; no modificar su logica ni conciliar financieramente desde este registro. |
| 11-12 | E9-11: los jobs deben seguir inactivos. El indice idempotente no autoriza cargos ni activa tareas. |
| 13 | Fix #663 de vinculos historicos. Validar resultados contra desembolsos y cuotas, incluyendo reversados y registros ajenos al conjunto candidato. Una inconsistencia exige detener la conciliacion y coordinar con Ronald/DBA; no relajar guardas ni ejecutar backfill manual adicional. |
| 14-15 | La estructura de reverso de pago depende del esquema del bloque 9; la auditoria del certificado se verifica separadamente en SeguridadDB. No emitir certificados hasta validar el flujo y sus permisos. |

Los bloques 6 y 13 no autorizan reclasificaciones ni movimientos contables. Las cuatro referencias `ASIENTO_LEGADO_NO_LOCALIZADO` previamente observadas pertenecian al ensayo sintetico revertido; no acreditan ausencia de asientos institucionales. No inventar asientos, reasignar asientos ajenos ni duplicar desembolsos.

## Ocho migraciones anteriores, separadas

El operador confirmo el 1 de diciembre de 2026 que ejecuto estas ocho migraciones; la evidencia de consultas de solo lectura esta en [e9-migraciones-verificadas-2026-12-01.md](e9-migraciones-verificadas-2026-12-01.md). No estan incluidas en los 15 bloques anteriores y tampoco se deben repetir:

- `202612020900_e906_resolucion` - CooperativaDB.
- `202612012300_e906_expediente` - SeguridadDB.
- `202612020901_e906_resolucion` - SeguridadDB.
- `202612020920_e907_firmas` - CooperativaDB.
- `202612020921_e907_firmas` - SeguridadDB.
- `202612020930_e911_vencimiento_aprobaciones` - SeguridadDB.
- `202612020940_e907_evidencia` - CooperativaDB.
- `202612020941_e907_evidencia` - SeguridadDB.

## Estado de comprobacion y tareas

- Verificacion independiente de las 15 migraciones en Azure: **no realizada en esta sesion**.
- SQL ejecutado por este agente: **ninguno**.
- Verificacion de tablas, columnas, restricciones, FK, indices, triggers, parametros y eventos de auditoria: **pendiente de evidencia de consulta posterior**; esto no implica volver a ejecutar scripts.
- Mantener `CRE_VENCER_APROBACIONES`, `CRE_CUOTAS_VENCIDAS` y `CRE_MORA` inactivas hasta certificacion/autorizacion separada.
- Para registrar verificacion independiente futura, anadir fecha, base, consultas read-only utilizadas y resultados resumidos; conservar este antecedente de confirmacion del operador.
