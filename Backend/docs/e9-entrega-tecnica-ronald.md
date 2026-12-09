# Entrega técnica E6/E9 para Ronald

**Corte:** 7 de diciembre de 2026 (America/Guayaquil). No se ejecutó SQL en Azure ni se cambiaron recursos WorkOS. Ronald continuará E9-08/E9-09; evitar editar su lógica en paralelo.

## Objetivo y alcance

Consolidar el estado de las historias trabajadas, verificar los merges remotos y documentar las migraciones pendientes con SQL completo. La rama de esta entrega es exclusivamente documental. No contiene cambios funcionales.

## Repositorios y cambios locales

- Backend `hugo-chicaiza/Banking-Platform`, `origin/develop` = `b9bf6346615967a17fbee70cd310b431431c5be2`, incluye #663, #661, #662, #664 y #665.
- Frontend `Djtv1304/banking-platform-front`, `origin/develop` = `60afe08a0b0a713057436f3f19e55879b45f1781`, incluye #223 y #225.

Estado al inicio del seguimiento: backend `f08fdb7` (#663) y frontend `52b8cbd` (#223). Referencias actuales de develop al 7-dic-2026: backend `b9bf6346615967a17fbee70cd310b431431c5be2`; frontend `60afe08a0b0a713057436f3f19e55879b45f1781`. #664 y #665 estan mergeados; sus checks CI y SonarCloud aprobaron.
- Checkout backend principal: rama `feat/backend-e3-01-tipos-vigencias`, remoto upstream gone, numerosos directorios/archivos untracked de otros trabajos. Se dejó intacto.
- Checkout frontend principal: `feat/frontend-375-catalogo-productos`, con merge inconcluso y cambios staged/unstaged en muchas áreas. Se dejó intacto.
- Worktree `Banking-E6-Integracion`, `feat/e9-integracion-local`, `df60275`: `Backend/docs/e908-migracion-base.md` modificado y `Backend/docs/e9-workos-staging.md` untracked. Se preservaron; no publicar porque no forman parte de la rama documental y pueden contener contexto sensible.
- Worktree `Banking-E908-Historic-Fix`, `fix/e908-historical-links`, `e350173`: limpio; su corrección ya está en #663.
- Worktrees `Banking-E9-Seguimiento-Validacion` y `Banking-E9-Documentos-Revision`: snapshots detached, sin cambios reportados en el último status.
- `Banking-E907-Backend`, `feat/e907-consentimiento`, HEAD `1faec55`: commits `e78fb18` y `1faec55` ya son ancestros de `origin/develop` (0 ahead/104 behind al corte), por lo que el codigo de consentimiento esta integrado. Siguen sin commit dos archivos de prueba modificados: `test_creditos_consentimiento_seguro.py`, `test_creditos_resolucion.py`.
- Worktree frontend E9 `feat/e9-integracion-local`, `35f59b4`, corresponde al trabajo del PR #223 ya mergeado. En `Banking-E906-Frontend` el branch `feat/e907-consentimiento` esta 0 ahead/66 behind y tiene `e2e/revision-credito.spec.ts` modificado sin commit; no se publico.

## Issues E6 trabajadas

No se repitió la certificación E6. El estado GitHub consultado marca cerradas las seis issues asignadas:

| Issue | Estado | Entrega/evidencia |
|---|---|---|
| [E6-01 #2](https://github.com/hugo-chicaiza/Banking-Platform/issues/2) | Cerrada | Apertura/anulación y auditoría; backend [#611](https://github.com/hugo-chicaiza/Banking-Platform/pull/611), merge `c9c689881adff154080712b31c7460b0b3298224`. |
| [E6-02 #391](https://github.com/hugo-chicaiza/Banking-Platform/issues/391) | Cerrada | Servicios de operación y consulta ampliada; evidencias anteriores conservadas. |
| [E6-03 #393](https://github.com/hugo-chicaiza/Banking-Platform/issues/393) | Cerrada | Cupos de cuenta solicitados por cliente; evidencia anterior. |
| [E6-04 #23](https://github.com/hugo-chicaiza/Banking-Platform/issues/23) | Cerrada | Bloqueo, desbloqueo, reactivación e inactivación; evidencia anterior. |
| [E6-05 #394](https://github.com/hugo-chicaiza/Banking-Platform/issues/394) | Cerrada | Retenciones; E4-07 era integración adicional, no bloqueo del criterio original. |
| [E6-06 #395](https://github.com/hugo-chicaiza/Banking-Platform/issues/395) | Cerrada | Cambio de subproducto; evidencia anterior. |

PR backend [#626](https://github.com/hugo-chicaiza/Banking-Platform/pull/626), merge `7c86a98e695708bc8ec28a7196e7c292a89a1e6b`, agregó infraestructura/pruebas QA con datos sintéticos; no es una nueva implementación de las seis historias.

## E9: estado, implementación y criterios aún pendientes

| Issue | Estado | Funcionalidad integrada | Pendiente para 100% operativo |
|---|---|---|---|
| [E9-01 #73](https://github.com/hugo-chicaiza/Banking-Platform/issues/73) | Cerrada | Configuración de productos, tasas/condiciones. | Parámetros `PorConfirmar` no son política real. |
| [E9-02 #68](https://github.com/hugo-chicaiza/Banking-Platform/issues/68) | Cerrada | Situación financiera de cliente. | — |
| [E9-03 #69](https://github.com/hugo-chicaiza/Banking-Platform/issues/69) | Cerrada | Consulta de buró. | — |
| [E9-04 #27](https://github.com/hugo-chicaiza/Banking-Platform/issues/27) | Cerrada | Solicitud/evaluación automática. | — |
| [E9-05 #70](https://github.com/hugo-chicaiza/Banking-Platform/issues/70) | Cerrada | Garantes/bienes. | Garante registrado no equivale a garantía constituida; respetar validación/evidencia. |
| [E9-06 #30](https://github.com/hugo-chicaiza/Banking-Platform/issues/30) | Abierta | Bandeja/expediente; `POST /api/v1/creditos/solicitudes/{idSolicitud}/resolucion`; decisión por niveles/votos, agencia, segregación, concurrencia y auditoría. Backend [#614](https://github.com/hugo-chicaiza/Banking-Platform/pull/614), frontend [#189](https://github.com/Djtv1304/banking-platform-front/pull/189). | Catálogo WorkOS carece de `cre-solicitar:aprobar`; la ruta falla cerrada, pero falta identidad real autorizada y recorrido operativo. No reutilizar permisos ajenos ni modificar roles compartidos. |
| [E9-07 #72](https://github.com/hugo-chicaiza/Banking-Platform/issues/72) | Abierta | Plan/PDF versionado y SHA-256, firmas/referencias, consentimiento versionado, evidencia, primas configurables por rango. PR backend [#616](https://github.com/hugo-chicaiza/Banking-Platform/pull/616), [#640](https://github.com/hugo-chicaiza/Banking-Platform/pull/640), [#643](https://github.com/hugo-chicaiza/Banking-Platform/pull/643); frontend [#190](https://github.com/Djtv1304/banking-platform-front/pull/190), [#206](https://github.com/Djtv1304/banking-platform-front/pull/206). | Faltan permisos `cre-documento`/`cre-documento:validar`, validación segregada y vinculación operativa al desembolso. Plantillas son borradores, no documentos oficiales. Consentimiento se invalida si cambia huella/versión de condiciones. |
| [E9-08 #31](https://github.com/hugo-chicaiza/Banking-Platform/issues/31) | Abierta | Desembolso SIS, multibanda, SOLCA, retencion, cuotas, comprobante/PDF, reverso y reconstruccion; backend #660/#663 y prueba SQL aislada #661; frontend #223. | #661 probo firmas/plan en SQL Server temporal, no el paquete completo ni Azure. Pendientes: verificacion independiente del esquema Azure, conciliacion institucional e integracion coordinada con Ronald. El operador informo haber ejecutado los 15 scripts por SSMS; no hay resultados SQL posteriores disponibles. Cuatro hallazgos sin asiento fueron del ensayo sintetico revertido; el mayor institucional sigue sin comprobarse. |
| [E9-09 #34](https://github.com/hugo-chicaiza/Banking-Platform/issues/34) | Abierta | Pago Decimal, parcial, idempotencia, reparto y reverso supervisado; `POST /api/v1/creditos/{idCredito}/pagos`. #662 agrega vista previa, certificado PDF auditado, cobro vencido y restauracion de estado; frontend #225. | Issue sigue abierta. Falta certificacion financiera institucional y efectivo; el operador reporto la ejecucion de #9/#10/#14/#15 junto con el resto del paquete; no existe verificacion independiente Azure en este corte. Ronald continua; no tocar logica en paralelo. |
| [E9-10 #35](https://github.com/hugo-chicaiza/Banking-Platform/issues/35) | Abierta | `GET /api/v1/creditos/{idCredito}/seguimiento`, `GET /api/v1/creditos/{idCredito}/liquidacion?fechaCorte=...`, #660/#223. | Validar esquema y saldos persistidos; liquidación anticipada depende E9-12/13. |
| [E9-11 #36](https://github.com/hugo-chicaiza/Banking-Platform/issues/36) | Abierta | Cálculo/tareas de mora y vencimiento en #660, sin activación. | Parámetros institucionales, deduplicación SQL; las tareas permanecen inactivas. |
| [E9-12 #37](https://github.com/hugo-chicaiza/Banking-Platform/issues/37) | Abierta | Sin entrega en esta línea. | Abono/cancelación; depende de pagos/liquidación/devengo. |
| [E9-13 #421](https://github.com/hugo-chicaiza/Banking-Platform/issues/421) | Abierta | Sin certificación reportada. | Devengo diario y estado de cartera, reglas aprobadas. |
| [E9-14 #422](https://github.com/hugo-chicaiza/Banking-Platform/issues/422) | Abierta | Sin certificación reportada. | Bandas, calificación/provisiones configuradas. |
| [E9-15 #71](https://github.com/hugo-chicaiza/Banking-Platform/issues/71) | Abierta | Sin entrega en esta línea. | Refinanciar/reestructurar; depende de E9-06/12/13. |
| [E9-16 #423](https://github.com/hugo-chicaiza/Banking-Platform/issues/423) | Abierta | Sin entrega en esta línea. | Débito automático después de validar núcleo de pagos E9-09. |
| [E9-17 #424](https://github.com/hugo-chicaiza/Banking-Platform/issues/424) | Abierta | Sin entrega en esta línea. | Cartera conciliada con E9-13/reportes oficiales. |

Estados Open/Closed consultados en GitHub el 7-dic. “Integrado” no significa “certificado operativamente”.

## Archivos, módulos, endpoints y cambios

**Backend #660/#663:** módulos de crédito en `Backend/app/modules/creditos/`: desembolso y reverso integrados al núcleo SIS; `pagos_api.py`; `seguimiento_api.py`; `solicitudes_api.py` (decisiones/condiciones); `firmas.py` (firmas, evidencias/requisitos); vencimiento/mora. Migraciones #663 en `Backend/migrations/cooperativa/202612071000_e908_historico_vinculos.up.sql`; diagnósticos en `Backend/scripts/sql/e908/`. El fix #663 no crea asientos ni saldos: completa vínculos nulos `IdCredito` por `IdSolicitud` bajo guardas.

**Frontend:** PR #189/#190/#206/#223 incorporan bandeja/expediente, firmas/documentos, primas configurables por rango y vistas de desembolso/pagos/seguimiento, navegación y tablas. PR #223 merge? en `52b8cbd` y PR #225 actualiz? develop a `60afe08`; su preview Worker no es despliegue institucional/productivo.

**Rutas relevantes observadas:**

- `POST /api/v1/creditos/solicitudes/{idSolicitud}/resolucion` — decisión de crédito.
- `POST /api/v1/creditos/{idCredito}/pagos` — pago de cuota.
- `GET /api/v1/creditos/{idCredito}/seguimiento` y `GET /api/v1/creditos/{idCredito}/liquidacion`.
- `GET /api/v1/creditos/solicitudes/{idSolicitud}/firmas`; subrutas `.../firmas/{version}/{tipo}/archivo-fisico`, `.../firmas/{version}/{tipo}/pdf`, `.../requisitos-desembolso` y `.../planes/{version}/evidencias-desembolso/{tipo}`. Confirmar OpenAPI vigente antes de automatizar.

## Tablas, restricciones y migraciones

Las ocho migraciones anteriores constan en `e9-migraciones-verificadas-2026-12-01.md` y no se repiten. Los **15 bloques reportados como ejecutados por el operador (no verificados independientemente)** (ocho E9-07/08, dos E9-09 base, dos E9-11, el fix #663 y dos migraciones nuevas de #662) tienen SQL integro, orden y diagnosticos en [e9-migraciones-pendientes-ssms.md](e9-migraciones-pendientes-ssms.md). No se volvio a ejecutar ninguno de esos 15. Ver el registro del operador y no repetirlos.

El esquema toca `Credito.Credito`, `Credito.CreditoEvento`, columnas/FK/índices únicos parciales de `Credito.CreditoDesembolso` y `Credito.CreditoCuota`, JSON del plan, metadatos de validación de evidencias, consentimiento de seguro/plan por versión, pagos/idempotencia, catálogos de auditoría/tareas e índice de mora. El nombre y estado esperado de cada constraint/índice está en el SQL fuente; no se afirma que esté aplicado hoy.

## Flujos contables y riesgos conocidos

- Desembolso usa SIS y contabilización por bandas; SOLCA se registra al desembolso y no debe volver a cargarse en cuotas. Retención depende del caso. Pagos/reversos pasan por mecanismo transaccional y reverso supervisado; no crear motor monetario/contable paralelo.
- **Cuatro referencias históricas:** `ASIENTO_LEGADO_NO_LOCALIZADO` apareció al ensayar datos sintéticos en laboratorio dentro de una transacción que se revirtió. Esas cuatro referencias no acreditan datos institucionales. Estado del mayor de la cooperativa: desconocido hasta consulta de fuente oficial por contabilidad/Ronald.
- **Reversados:** reconstruirlos como cartera activa sería incorrecto. Confirmar estado, identificador del asiento original y espejo/reverso; el neto debe neutralizarse con trazabilidad.
- **Bloque 13 global:** puede abortar por registros ajenos al subconjunto histórico candidato (estado no desembolsado, desembolso ausente/duplicado, discrepancia o huérfano). No relajar validaciones; clasificar la fila y coordinar DBA/Ronald.
- **Duplicación de conciliación:** verificar cardinalidad por transacción; un asiento de origen compartido entre varios movimientos puede contarse más de una vez. El diagnóstico es read-only, no instrucción para DML ni reclasificación.
- Bloques 6 y 13 deben esperar la prevalidación limpia, mayor trazable y revisión de Ronald. No se ejecutó DDL/DML Azure.

## WorkOS, permisos y seguridad

E9-06 mantiene middleware oficial WorkOS y falla cerrado. Evidencia previa: falta `cre-solicitar:aprobar`; `org-aprobador-credito` sin miembros y sin permisos compatibles. E9-07: faltan `cre-documento` y `cre-documento:validar`. No crear usuarios/roles/organizaciones, no reasignar permisos cruzados ni eludir verificaciones. Las pruebas controladas alternativas verificaron reglas de autorización (agencia/nivel/segregación), pero no sustituyen la autorización efectiva con identidad WorkOS QA ni una certificación operativa. Plantillas de pagaré/contrato continúan siendo borradores técnicos; no emitir como oficiales sin aprobación.

## Commits funcionales incluidos en la integracion E9

La rama consolidada que llego a PR #660 incluyo, entre otros commits verificables de desarrollo: `aa5c29d` (PDF/plan E9-07), `a4b92c0` (distribucion contable multibanda), `37e4679` (productor SIS), `a6502b3` (POST y validacion de evidencias), `c35d546` (deposito en garantia), `3cdb75e` (reverso de desembolso), `61e2611` (reconstruccion historica), `748621e` (trazabilidad de auxiliar) y `15d14f6` (reverso de pago/mora). La integracion de #660 en develop es `3066b61753c82d2738a5f8bf6261015131d15c89`. El fix #663 es `e350173` en su rama y merge commit `f08fdb74f07f7f5e95468c786135dd6e3b375158`.

## PR, commits, CI y despliegue

| PR | Repo/alcance | Merge commit | Checks observados |
|---|---|---|---|
| [#611](https://github.com/hugo-chicaiza/Banking-Platform/pull/611) | Backend E6-01 | `c9c689881adff154080712b31c7460b0b3298224` | Merge confirmado. |
| [#626](https://github.com/hugo-chicaiza/Banking-Platform/pull/626) | Backend QA E6 | `7c86a98e695708bc8ec28a7196e7c292a89a1e6b` | Merge confirmado; evidencia sintética. |
| [#614](https://github.com/hugo-chicaiza/Banking-Platform/pull/614) / [#189](https://github.com/Djtv1304/banking-platform-front/pull/189) | E9-06 backend/front | `05530cca…` / `0b3bb6f9…` | Merged; CI/Sonar anteriores aprobados. |
| [#616](https://github.com/hugo-chicaiza/Banking-Platform/pull/616) / [#190](https://github.com/Djtv1304/banking-platform-front/pull/190) | E9-07 backend/front | `b9f64389…` / `b2713e65…` | Merged. |
| [#640](https://github.com/hugo-chicaiza/Banking-Platform/pull/640) | Aprobación vigente para firmas | `31c26d28…` | Merged. |
| [#643](https://github.com/hugo-chicaiza/Banking-Platform/pull/643) / [#206](https://github.com/Djtv1304/banking-platform-front/pull/206) | Primas configurables | `ba953427…` / `f2d630f7…` | Merged. |
| [#660](https://github.com/hugo-chicaiza/Banking-Platform/pull/660) / [#223](https://github.com/Djtv1304/banking-platform-front/pull/223) | E9-08–11 | `3066b617…` / `52b8cbd6…` | Backend CI/concurrencia/matriz/Sonar pass; job migración-copy skipped. Front lint/build, audit, Semgrep, Gitleaks, Sonar pass; Workers preview pass. |
| [#663](https://github.com/hugo-chicaiza/Banking-Platform/pull/663) | Vínculos históricos E9-08 | `f08fdb74f07f7f5e95468c786135dd6e3b375158` | CI, SonarCloud y matriz pass; 7 pruebas estáticas de SQL; job migración-copy skipped. |
| [#661](https://github.com/hugo-chicaiza/Banking-Platform/pull/661) | Prueba SQL temporal de firmas/plan | `0b7ad4eb...` | CI/concurrencia pass; ejecuto migraciones de firmas y plan en SQL temporal, no Azure. |
| [#662](https://github.com/hugo-chicaiza/Banking-Platform/pull/662) | E9-09 backend: preview, certificado, controles | `50dd75b96aa6785f4f6a1cbab7a71a3741ec3432` | CI, Sonar y matriz pass; job migracion-copy `skipping`. |
| [#225](https://github.com/Djtv1304/banking-platform-front/pull/225) | E9-09 frontend | `60afe08a...` | lint/build, audit, Semgrep, Gitleaks, Sonar y preview pass; 55 pruebas navegacion y 2 Playwright con API simulada. |
PR frontend [#224](https://github.com/Djtv1304/banking-platform-front/pull/224) se cerro sin merge; no contar como integracion.

En esta revisión no hay evidencia de despliegue productivo/dev posterior a #660/#663; no afirmar despliegue verificado. La prueba de preview frontend no equivale a publicación productiva.

## Resultados de pruebas y límites de certificación

- #660: evidencia histórica reportó 7,434 pruebas backend pasadas, 613 omitidas, 20 warnings, cobertura 84.06%; concurrencia SQL/matriz/CI/Sonar aprobados. La aplicación migratoria en copia se omitió. No se repitieron suites completas.
- #663: 7 pruebas dirigidas de contrato SQL, Ruff/diff check, CI/Sonar y matriz aprobados; migración-copy `skipping`. No prueba T-SQL en SQL Server.
- #661: test de integracion aplico las migraciones reales de firmas E9-07 y plan E9-08 en SQL Server temporal; verifico recuperacion y conservacion del PDF. No aplico Azure ni todo el paquete.
- #662: 152 pruebas dirigidas; CI, Sonar y matriz aprobados; migracion-copy `skipping`. #225: 55 pruebas de navegacion y 2 Playwright con API simulada; no acredita cobro financiero real.
- #223: lint/build, npm audit, Semgrep, Gitleaks, Sonar y Worker preview aprobados; preview no es despliegue institucional.
- Las ocho migraciones previas constan como confirmadas manualmente por el usuario el 1-dic con consultas de solo lectura en el registro de continuidad. El operador confirmo la ejecucion manual de los 15 scripts nuevos por SSMS el 7-dic; no hay resultados posteriores ni verificacion independiente de Azure. No reejecutarlos.
- Distinguir: código implementado e integrado ≠ esquema aplicado; pruebas unitarias/sintéticas ≠ recorrido financiero institucional; CI/Sonar ≠ despliegue; merge ≠ issue cerrada/certificada.

## Pasos concretos para Ronald

1. Continuar E9-08/E9-09 sobre `origin/develop` `b9bf634` (backend) y `60afe08` (frontend). #663 ya est? mergeado; no duplicar su PR ni merge. El usuario confirm? las 15 migraciones mediante SSMS: no reejecutarlas; obtener/verificar resultados de esquema de solo lectura cuando est?n disponibles.
2. Revisar sus cambios de esquema frente a [paquete SQL](e9-migraciones-pendientes-ssms.md) antes de pedir ejecución manual. Congelar/coordinar DDL de Crédito, pagos y mora.
3. Obtener diagnósticos read-only históricos. Cruzar `IdTransaccionDesembolso`, `IdSolicitud`, `IdCredito`, cuotas y asientos/reversos en el mayor institucional. Confirmar si las cuatro referencias vistas son exclusivamente prueba sintética; esta entrega no determina el mayor real.
4. Revisar guardas de #663 con reversados incluidos. Confirmar backfill solo en `IdCredito IS NULL`; demostrar que ambigüedades/duplicados/orfandad/inconsistencia abortan. No convertir filas globales inesperadas en excepciones silenciosas.
5. En E9-09 validar idempotencia/concurrencia, distribución de cuotas/rubros, agencia/actor, reverso TRX-03, pagos posteriores, garantías, conciliación y cierre de caja E7-04. No duplicar núcleo monetario ni asiento.
6. No activar `CRE_CUOTAS_VENCIDAS`, `CRE_MORA` ni `CRE_VENCER_APROBACIONES`; no generar recargos con parámetros `PorConfirmar`.
7. Cerrar issues solo luego de criterios completos, permisos/esquema reales, pruebas pertinentes, CI/Sonar, despliegue y conciliación verificables.

**No reimplementar sin necesidad:** SIS/desembolso, multibanda, SOLCA, retención, comprobante/PDF, reverso y reconstrucción #660/#663; pagos/seguimiento de #660; UI de #223; decisiones E9-06 #614/#189; firmas base #616/#190 y primas #643/#206. Extender solo un criterio faltante confirmado contra el código actual.


## Addendum: confirmaci?n de ejecuci?n SQL (7-dic-2026)

El operador confirm? haber ejecutado manualmente por SSMS los 15 bloques de `e9-migraciones-pendientes-ssms.md` en CooperativaDB y SeguridadDB. Se registraron por separado en `e9-migraciones-confirmadas-operador-2026-12-07.md`. Esta es una confirmaci?n del operador: no se recibieron salidas de verificaci?n posteriores ni se consult? Azure desde esta entrega. No volver a ejecutar los 15 bloques. Las ocho migraciones del corte 1-dic son un grupo separado y no forman parte de esos 15.

Las ramas principales permanecen intactas: backend `feat/backend-e3-01-tipos-vigencias` con archivos/directorios locales no atribuibles con certeza a esta entrega; frontend `feat/frontend-375-catalogo-productos` con merge inconcluso y cambios staged/unstaged en varias areas. No se publico nada desde esos checkouts. Las seis issues E6 consultadas (#2, #391, #393, #23, #394, #395) aparecen cerradas en GitHub; se reutilizan evidencias anteriores y no se afirma una recertificacion operativa integral en este corte. E9-06 #30, E9-07 #72, E9-10 #35 y E9-11 #36 permanecen abiertas. E9-08 #31 y E9-09 #34 siguen bajo trabajo de Ronald; no modificar su logica de negocio.

## Estado de la entrega documental actual

La actualizacion del registro y la continuidad esta aislada en la rama `docs/e9-migrations-operator-confirmed`, basada en backend develop `b9bf634`. No contiene logica funcional. El SQL archivado esta completo en `e9-migraciones-pendientes-ssms.md`, pero se conserva para auditoria y comparacion; no instruye repetir la ejecucion. La confirmacion del operador no acredita por si sola la correcta aplicacion de cada bloque ni el estado operativo de las historias.

## Esta entrega documental

Los documentos E9 fueron integrados por PR [#664](https://github.com/hugo-chicaiza/Banking-Platform/pull/664) y [#665](https://github.com/hugo-chicaiza/Banking-Platform/pull/665); commits de merge `d4b1471` y `b9bf634`, CI/Sonar aprobados. La ejecucion de 15 migraciones es confirmacion del operador, no verificacion independiente de Azure.

## Inventario local adicional conservado

Otros worktrees con cambios locales preservados y no incluidos en esta entrega: backend `Banking-E901-Backend` (administracion de catalogos/vinculos y tests) y `Banking-E903-back` (permisos/router de buro, dos modulos nuevos y tests); frontend `Banking-E901-Frontend` (mensajes de catalogo), `Banking-E903-front` (ficha de cliente y dos archivos buro) y `Banking-E906-Frontend` (test E2E de revision). `Banking-E908-Frontend` tiene un directorio de integracion anidado sin trackear; su worktree hijo `Banking-E9-Integracion-Frontend` esta limpio. No se modificaron ni incluyeron en el PR documental.

La rama backend principal conserva directorios untracked de E1/E3/E6, diagnosticos y migraciones locales. La rama frontend principal conserva merge inconcluso y cambios staged/unstaged en catalogos, clientes, contabilidad, cuentas y mas. No se pudieron atribuir con certeza a esta entrega; se dejaron intactos.

## Inventario detallado del SQL pendiente

- `202612031700`: crea `Credito.Credito` y `Credito.CreditoEvento`, trigger inmutable; agrega campos de enlace/pago/impuesto/neto a `Credito.CreditoCuota` y `Credito.CreditoDesembolso`; define FK, CHECK e indices unicos filtrados `UX_E908_Cuota_CreditoNumero` y `UX_E908_Desembolso_Credito`.
- `202612031710`: agrega `PlanEstructurado` con CHECK `ISJSON`; `202612031720`: agrega `ValidadoPor`/`ValidadoUTC` a evidencia.
- `202612031730`: ajusta el CHECK de estado de cuota para soportar reverso; `202612031731`: registra `CRE-REVERSO` en SeguridadDB.
- `202612031740`: crea filas de credito/historial para candidatas validas; no crea asientos. `202612071000` completa solo IdCredito nulos en desembolsos/cuotas por IdSolicitud y aborta ante inconsistencias.
- `202612031750`: consentimiento por solicitud con PK/FK; `202612031751`: consentimiento por `(IdSolicitud,VersionPlan)`, PK compuesta, FK a version de plan y CHECK de origen.
- `202612031800`: actualiza CHECK de cuota y crea `CreditoCuotaPagoMora`, `CreditoCuotaPagoReverso`, `CuentaPagoRubro` e indices idempotentes. `202612031801`: eventos `CRE_PAGO`/`CRE_CANCELADO`.
- `202612041000`: evento `CRE_CUOTA_VENCIDA` y tareas E9-11 inactivas. `202612041001`: indice unico `UX_E911_CreditoCuotaMora_Cuota_Fecha` por cuota/fecha.

La definicion completa de todas las columnas, tipos, defaults, FK, CHECK, triggers e indices esta en [e9-migraciones-pendientes-ssms.md](e9-migraciones-pendientes-ssms.md). PR #661 probo las migraciones reales de firmas y plan estructurado en SQL Server temporal, con recuperacion/conservacion del PDF; esto no confirma aplicacion en Azure. La migracion #663 202612071000 tiene pruebas estaticas, no ejecucion T-SQL real. Las migraciones #662 202612071010/011 tampoco tienen evidencia de ensayo local en motor SQL real en este corte. La confirmaci?n posterior de ejecuci?n Azure por el operador est? registrada aparte y no sustituye evidencia de resultados.

PR backend [#617](https://github.com/hugo-chicaiza/Banking-Platform/pull/617), merge `5f43675b4595d78e53391ce8b94b8f38baf8de02`, integra el vencimiento de aprobaciones; no activar `CRE_VENCER_APROBACIONES`.
