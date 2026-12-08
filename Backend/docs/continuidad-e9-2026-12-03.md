# Continuidad E9 â€” 3 de diciembre de 2026

## Estado y reglas para retomar

- No repetir la certificaciÃ³n de E6: sus correcciones estÃ¡n integradas y las evidencias anteriores se conservan en `diagnostico-issues-2026-11-23.md` y `E6-QA-local/continuidad-certificacion-e6-2026-12-03.md`.
- No crear ni modificar usuarios, roles, permisos, organizaciones o entornos WorkOS. No mapear permisos de otros dominios a aprobaciones de crÃ©dito.
- No ejecutar migraciones en Azure ni tocar sus datos. El paquete para SSMS estÃ¡ en [e9-paquete-migraciones-ssms.md](e9-paquete-migraciones-ssms.md).
- Mantener `CRE_VENCER_APROBACIONES` inactiva.
- Issues #30, #72 y #31 siguen abiertas. Ninguna se cierra solo por tener PR mergeados o pruebas controladas.

## E9-06 #30 â€” decisiones por nivel

Los PR backend [#614](https://github.com/hugo-chicaiza/Banking-Platform/pull/614) y frontend [#189](https://github.com/Djtv1304/banking-platform-front/pull/189) estÃ¡n integrados. La implementaciÃ³n conserva middleware WorkOS, permiso exacto `cre-solicitar:aprobar`, agencia, jerarquÃ­a, segregaciÃ³n y concurrencia. La certificaciÃ³n controlada previa cubriÃ³ los cuatro criterios con dependencias reales de autorizaciÃ³n y laboratorio SQL Server/MongoDB aislado; el resultado incluÃ­a 102 pruebas dirigidas, concurrencia, rollback y recuperaciÃ³n.

La lectura WorkOS del 2026-12-03 estÃ¡ detallada en [e9-workos-staging.md](e9-workos-staging.md). `EnquoCoop` tiene 18 membresÃ­as activas y `Test Organization` no tiene membresÃ­as activas. `org-aprobador-credito` no tiene miembros y solo concede lectura/exportaciÃ³n de productos. No existe `cre-solicitar:aprobar`, `cre-documento` ni permiso de aprobaciÃ³n de crÃ©dito compatible. No se asignÃ³ ningÃºn rol ni permiso. La ruta falla cerrada con 403 cuando el permiso no estÃ¡ presente; esto no causa errores de arranque o despliegue, pero no certifica operaciÃ³n real con un aprobador WorkOS y deja #30 abierta.

## E9-07 #72 â€” plan, documentos, garantÃ­as y seguro

Los PR base backend [#616](https://github.com/hugo-chicaiza/Banking-Platform/pull/616) y frontend [#190](https://github.com/Djtv1304/banking-platform-front/pull/190) estÃ¡n integrados. El PR backend [#643](https://github.com/hugo-chicaiza/Banking-Platform/pull/643) y frontend [#206](https://github.com/Djtv1304/banking-platform-front/pull/206) integraron la configuraciÃ³n de primas por rango y se preservaron.

El cÃ³digo versiona y verifica por SHA-256 los PDF del plan, conserva versiones previas descargables, guarda el consentimiento del seguro por huella de condiciones y versiÃ³n aprobada, registra las copias firmadas o su referencia fÃ­sica y mantiene evidencias de garantÃ­a/seguro pendientes hasta una validaciÃ³n segregada. Las propuestas de pagarÃ© y contrato siguen rotuladas `BORRADOR QA - SIN VALIDEZ`; no son documentos institucionales aprobados. La configuraciÃ³n de rangos es parametrizable; no se inventan porcentajes ni reglas monetarias.

En esta sesiÃ³n se aÃ±adieron pruebas unitarias dirigidas para impedir que una huella de seguro modificada confirme el crÃ©dito y para verificar el vÃ­nculo del consentimiento a la versiÃ³n del plan. Resultado de la lÃ­nea backend: 13 pruebas dirigidas aprobadas; Ruff check y format aprobados. En frontend, Playwright aprobÃ³ la prueba sintÃ©tica que invalida consentimiento al cambiar la simulaciÃ³n y envÃ­a la nueva huella. El cÃ³digo de confirmaciÃ³n estÃ¡ en la rama local `feat/e907-consentimiento` (backend `1faec55`, frontend `9c157a9`, ademÃ¡s de pruebas locales sin commit); no se abriÃ³ otro PR ni se publicaron estos cambios.

Pendiente para certificaciÃ³n operativa: WorkOS no contiene `cre-documento` ni `cre-documento:validar`; no hay asignaciÃ³n compatible que pueda hacerse sin elevar privilegios cruzados. La ausencia mantiene las acciones bloqueadas. Validar una evidencia requiere ademÃ¡s documento/fuente institucional verificable; la existencia de garante o una referencia sin validaciÃ³n no significa garantÃ­a constituida ni seguro aceptado. E9-08 debe permanecer bloqueado frente a requisitos sin validar.

## E9-08 #31 â€” desembolso y conciliaciÃ³n histÃ³rica

La rama backend local `feat/e908-desembolso` parte del merge de develop `24055d8`; integra el desembolso HTTP/SIS, contabilizaciÃ³n multibanda, SOLCA una sola vez, retenciÃ³n cuando aplica, crÃ©dito, cuotas, comprobante/PDF, reverso mediante autorizador y reconstrucciÃ³n histÃ³rica idempotente. El backend pasÃ³ 90 pruebas dirigidas despuÃ©s de integrar la configuraciÃ³n de seguros de #643. Playwright pasÃ³ un escenario sintÃ©tico de interfaz; no representa integraciÃ³n monetaria real. El ensayo histÃ³rico sintÃ©tico tratÃ³ cuatro solicitudes dentro de una transacciÃ³n aislada y la revirtiÃ³.

La consulta de conciliaciÃ³n no encontrÃ³ aÃºn asiento legible para los desembolsos histÃ³ricos sintÃ©ticos (`ASIENTO_LEGADO_NO_LOCALIZADO`). No se deben inventar asientos ni trasladar saldos con DML; el mapeo y la conciliaciÃ³n deben validarse contra el mayor institucional y aplicar el mecanismo oficial E2-01. El merge de E9-08 sigue bloqueado hasta ejecutar/verificar el paquete SQL compatible y completar esa conciliaciÃ³n. No se ha hecho push ni se ha creado PR para esta rama en esta sesiÃ³n.

## Migraciones y evidencia del laboratorio

El paquete SSMS tiene ocho scripts en el orden documentado: `1700`, `1710`, `1720`, `1730`, `1731` (SeguridadDB), `1740`, `1750` y `1751`; los dos Ãºltimos pertenecen a CooperativaDB. Los ocho bloques del documento se cotejaron contra sus scripts versionados y coinciden. No se ejecutÃ³ DDL en Azure. Las repeticiones de `1750`/`1751` aprobadas en esta sesiÃ³n fueron Ãºnicamente contra el SQL Server local aislado; no prueban el esquema compartido.

Las pruebas de consentimiento/evidencia en local no certifican WorkOS real, el mayor contable de Azure, la validez institucional de documentos, la constituciÃ³n de garantÃ­as ni la aceptaciÃ³n de pÃ³lizas. No afirmar CI, SonarCloud o despliegues para las ramas locales no publicadas.

## E9-09 a E9-15 â€” dependencias funcionales revisadas

Esta revisiÃ³n se hizo sobre `origin/develop` (`ba95342`) y los contratos GitHub de #34, #35, #36, #37, #421 y #422. No se volviÃ³ a consultar WorkOS ni a diagnosticar la conciliaciÃ³n histÃ³rica de #31.

- **E9-09 #34, cobro de cuota:** en develop no estÃ¡n las rutas `POST /creditos/{idCredito}/pagos` ni `POST /caja/jornadas/{id}/pagos-credito`, ni un servicio que aplique pagos a `CreditoCuotaPago`. El laboratorio local sÃ­ contiene `CreditoCuotaPago`, `CreditoCuotaMora` y columnas de pago acumulado; esto demuestra esquema en ese laboratorio, no un flujo operativo en develop. El contrato tambiÃ©n depende del crÃ©dito creado y enlazado por E9-08 y del pago de ventanilla E7-04. No hay implementaciÃ³n que pueda cerrarse sin desarrollar el flujo financiero.
- **E9-10 #35, seguimiento y liquidaciÃ³n:** develop ofrece consultas de planes por `IdSolicitud`, pero no las rutas de crÃ©dito por `IdCredito`, sus cuotas/pagos/mora/eventos ni la liquidaciÃ³n a una fecha del contrato. Requiere el identificador y las relaciones de `Credito.Credito` de E9-08, aÃºn no integrados en develop. La liquidaciÃ³n depende ademÃ¡s de saldos de pago y mora coherentes con E9-09/E9-11.
- **E9-11 #36, mora y vencimiento:** el mÃ³dulo `Backend/app/modules/creditos/vencimiento.py` implementa Ãºnicamente el vencimiento de aprobaciones no desembolsadas. No existen los ejecutores `CRE_CUOTAS_VENCIDAS` ni `CRE_MORA`. `Condiciones.dias_gracia_mora` existe en la configuraciÃ³n E9-01; los rangos `recargos` estÃ¡n versionados como `PorConfirmar=1`, asÃ­ que no se deben aplicar como polÃ­tica real hasta su aprobaciÃ³n. La migraciÃ³n 202612020930 registra Ãºnicamente `CRE_VENCER_APROBACIONES`; esa tarea debe permanecer inactiva. Las dos tareas faltantes dependen del crÃ©dito de E9-08 y de que E9-09 mantenga actualizado el capital pagado.
- **E9-12 #37:** depende de cobros E9-09 para distinguir capital vencido de capital prepagable, de liquidaciÃ³n a fecha de E9-10 y de guardar la nueva versiÃ³n PDF con E9-07; no se encontraron operaciones `AbonoCapital` o `Cancelacion` integradas en develop.
- **E9-13 #421:** no hay proceso `CRE_DEVENGO`, entidad de devengo por crÃ©dito/fecha ni cambios de estado de cartera. Depende del estado de mora de E9-11 y del crÃ©dito enlazado por E9-08.
- **E9-14 #422:** no hay cÃ¡lculo mensual de calificaciÃ³n/provisiÃ³n ni barrera del cierre mensual que compruebe esos resultados. Depende de E9-13; los rangos de categorÃ­as siguen marcados por confirmar, por lo que no se inferirÃ¡n porcentajes.
- **E9-15 #71:** no hay flujo de refinanciaciÃ³n/reestructuraciÃ³n. Depende de abonos/liquidaciÃ³n E9-12, devengo E9-13 y decisiones por nivel E9-06.
- **E9-16 #423, dÃ©bito automÃ¡tico:** depende del pago de cuota E9-09 (#34); no se debe automatizar un dÃ©bito antes de tener el mismo nÃºcleo de pagos, idempotencia, contabilizaciÃ³n y reverso probado.
- **E9-17 #424, listado de cartera:** depende de devengo/estado de cartera E9-13 (#421) y del motor de reportes E8-03 (#414); sus totales deben conciliar con los auxiliares contables, asÃ­ que un reporte aislado no cumple el contrato.

El inventario actual de issues abiertas no muestra otra historia E9 posterior que pueda completarse con solo la funcionalidad ya integrada en develop. E9-16 y E9-17 tambiÃ©n quedan en la cadena indicada. Los objetos contables y de cuotas del laboratorio permiten pruebas sintÃ©ticas futuras, pero no sustituyen las migraciones y flujos de negocio que faltan en develop. No se habilitÃ³ ni se ejecutÃ³ ninguna tarea E9-11 en una base compartida.


## Avance local E9-09/E9-10 - 2026-12-03

Rama backend local: feat/e9-integracion-local. Rama frontend local: feat/e9-integracion-local, en worktree Banking-E908-Frontend/Banking-E9-Integracion-Frontend. Las ramas de origen y develop remoto no se modificaron.

E9-09: se implementaron el distribuidor Decimal por cuota y rubro, POST /creditos/{idCredito}/pagos sobre el nucleo transaccional SIS, idempotencia, validacion de titular/agencia, asignaciones de mora por pago, contabilizacion de CARTERA por bandas y migraciones 202612031800/1801. Se corrigio el origen de plantilla CREDITOS a CREDITO despues de probar el CHECK real del laboratorio. Se conserva el historial en CreditoEvento y en el nucleo/auditoria del movimiento. La API exige el permiso efectivo cre-pago ademas del rol CAJERO; el cambio local del catalogo de roles no otorga el permiso en WorkOS. Debe permanecer fail-closed si el claim no existe.

E9-10: se agregaron GET /creditos/{idCredito}/seguimiento y GET /creditos/{idCredito}/liquidacion?fechaCorte. Las consultas se limitan por agencia, separan pagos reversados y exponen el exigible vencido sin presentar interes futuro como cancelacion anticipada. No se formula una cotizacion oficial de pago total porque aun falta la regla de devengo/cancelacion de E9-13/E9-12.

Pruebas backend: 95 pruebas unitarias de credito pasaron; Ruff y Pyright dirigidos pasaron; OpenAPI registro los tres operationId. Ambas migraciones se ensayaron dos veces consecutivas dentro de transacciones revertidas en CooperativaDB_E7_Actual_Lab y SeguridadDB_E7_Actual_Lab. Cinco consultas SQL de seguimiento/liquidacion compilaron y ejecutaron con IdCredito inexistente dentro de la misma prueba revertida. Esto valida esquema y sintaxis, no un recorrido con credito sintetico ni contabilizacion real.

Frontend: se integraron localmente las ramas E9-07 consentimiento y E9-08 desembolso. Se agregaron vistas de pago y seguimiento con control por rol. TypeScript, ESLint dirigido y 54 pruebas de navegacion pasaron. No se ejecuto Playwright de los nuevos flujos.

Pendientes funcionales concretos: la ruta HTTP de reverso E9-09 no se expuso; ReversoPago solo es un callback interno y aun falta cerrar el caso de pago total con garantia liberada sin reabrir el credito dejando colateral sin retener. El cobro no se integro todavia a POST /caja/jornadas/{id}/pagos-credito y el cierre de jornada E7-04. Las cuentas contables de SEGUROS/IMPUESTOS requieren configuracion aprobada; el pago falla cerrado si faltan. Faltan recorridos HTTP con datos sinteticos persistidos y comprobacion del asiento contra la matriz real del producto. En el corte del 3-dic, las migraciones 1800 y 1801 estaban pendientes. El operador confirm? despu?s la ejecuci?n manual de los 15 bloques del paquete el 7-dic; esa confirmaci?n no se verific? independientemente y no deben reejecutarse.

No hay PR, CI, SonarCloud, despliegue, issue cerrada o merge remoto de E9-09/E9-10.


Validacion adicional: 95 pruebas unitarias del modulo de creditos, Ruff y Pyright pasan. La suite frontend completa paso 168 archivos/1587 tests, npm run typecheck, npm run build y ESLint localizado pasaron. La suite general de Backend y el conjunto tests/unit se detuvieron tras quedarse esperando una solicitud de loopback; sus resultados son incompletos y no se declaran aprobados. El lint global del frontend tambien quedo esperando sin salida; ESLint dirigido si termino correctamente.

## Consolidacion local E9 - 2026-12-07

Se recupero la capacidad de ejecutar procesos locales. Los worktrees existentes se conservaron. `origin/develop` se actualizo en ambos repositorios. E6 no se volvio a diagnosticar: los PR E6 anteriores ya estan integrados segun las evidencias existentes.

Los PR E9-06 #614/#189, E9-07 #616/#190 y #643/#206, y el PR de vencimiento de aprobaciones #617 ya aparecen mergeados en sus respectivos `develop`. CI/SonarCloud de #614/#616 y CI/SonarCloud/Workers Builds de #189/#190 aparecen aprobados; la tarea `CRE_VENCER_APROBACIONES` continua sujeta a la regla previa de permanecer inactiva.

La rama local `feat/e9-integracion-local` de backend conserva los commits E9-08/E9-09/E9-10 anteriores y los cambios de reverso de pago y tareas E9-11. Ruff paso; Pyright dirigido paso con cero errores; las pruebas dirigidas de pagos, TRX-03, mora, vencimiento y tareas pasaron: 66 pruebas. No se repitieron las 95 pruebas anteriores ni la suite general. No hubo conexion SQL local disponible para validar estos dos scripts nuevos; no se ejecutaron en Azure.

El reverso de pagos se expone por el mecanismo existente de TRX-03, conservando supervisor, agencia, separacion de funciones, validacion de pagos posteriores y proteccion de retenciones/garantias ya liberadas. La mora diaria utiliza la tasa aprobada vigente y el recargo regulatorio configurado; no crea cargos con parametros no confirmados. `CRE_CUOTAS_VENCIDAS` y `CRE_MORA` se registran inactivas y sin ejecucion manual. No se activo ni modifico `CRE_VENCER_APROBACIONES`.

La rama local E9 de frontend ya se integro localmente con el `origin/develop` actualizado. Se resolvieron los conflictos de `playwright.config.ts` y `src/app/navigation/navigation.test.ts` manteniendo los modos de idioma, depositos, situacion/desembolso y las entradas de cartera autorizadas; la matriz de menu no concede alertas al rol AUDITOR. Vitest dirigido de navegacion y credito paso 54/54. Falta concluir el commit de merge, ejecutar build y publicar el PR.

Los bloques 11 y 12 del [paquete SQL](e9-paquete-migraciones-ssms.md) coinciden exactamente con sus migraciones versionadas. Orden: ejecutar primero los bloques anteriores que no esten ya aplicados, luego #9 `202612031800_e909_pagos` en CooperativaDB, #10 `202612031801_e909_pagos` en SeguridadDB, #11 `202612041000_e911_cuotas_vencidas` en SeguridadDB y #12 `202612041001_e911_mora_idempotencia` en CooperativaDB. No repetir migraciones que ya fueron confirmadas; usar sus consultas previas/posteriores de solo lectura. Al 3-dic, los bloques 9-12 estaban pendientes; la confirmaci?n posterior del operador se registra en el addendum del 7-dic. No se dispone de resultados posteriores de esquema Azure. Los bloques 11 y 12 no activan tareas ni cambian registros de cartera.

E9-09 #34 y E9-10 #35 tienen ahora implementaciones locales de pagos, seguimiento y liquidacion; aun requieren aplicar/verificar sus migraciones y recorrido financiero persistido integrado a caja antes del merge. E9-11 #36 tiene calculo puro y ejecutores locales, pero permanece incompleta hasta certificar persistencia SQL, parametros institucionales y tareas; #30, #72 y #31 conservan los bloqueos WorkOS/documentales/conciliacion ya documentados, sin repetir su diagnostico. Ninguna issue se cierra por estos cambios locales.

Estado de publicacion al actualizar este documento: las ramas de integracion no se han empujado y no hay PR nuevo para E9-08 a E9-11. No declarar merge, despliegue o certificacion operativa para estos cambios hasta que CI/SonarCloud y las dependencias de esquema esten verificadas. El checkout principal del frontend conserva su merge pendiente y cambios ajenos a esta rama; no se modifico ni se descarto.

## Consolidación E9 posterior — 2026-12-07

**Actualización que sustituye al estado de publicación indicado en el apartado anterior.** Se recuperó y publicó la rama de integración local sin tocar los cambios no relacionados del checkout principal frontend ni los archivos locales de documentación privados/no versionados.

- Backend PR [#660](https://github.com/hugo-chicaiza/Banking-Platform/pull/660), rama `feat/e9-integracion-local`, base develop `d832926`, HEAD `79d69de`. Incluye el acumulado E9-08 a E9-11 local y las correcciones de mora/reverso, pruebas y migración histórica. Ruff/format y Pyright pasan; validación dirigida de pagos, mora, vencimientos y consentimiento: 32 passed, 1 skipped. Las validaciones que inicialmente fallaron en CI se corrigieron y sus pruebas dirigidas pasan (83 pruebas combinadas de autorización, auditoría transaccional e intercalación); CI del nuevo HEAD todavía estaba ejecutándose al actualizar este documento. SonarCloud, concurrencia SQL y matriz contable del último run aparecen aprobados; la aplicación de migraciones en copia fue omitida por workflow no configurado.
- Frontend PR [#223](https://github.com/Djtv1304/banking-platform-front/pull/223), rama `feat/e9-integracion-local`, base develop `a112199`, HEAD `d7e9408`. Integra navegación y pantallas E9-08 a E9-10, manteniendo cambios recientes de develop. El build y 54 pruebas Vitest pasan; Playwright dirigido para desembolso simulado pasó antes de extraer la tabla común. SonarCloud pasa tras reducir duplicación por `TablaCredito`; lint de GitHub señaló imports relativos, corregidos usando alias absoluto. CI, Semgrep y preview de Cloudflare del nuevo HEAD seguían en ejecución al registrar este estado.
- No se hizo merge ni despliegue de estos PR. Aunque el código se publicó, sus checks de nuevo HEAD aún están en proceso y las migraciones #9–#12 del paquete SSMS no están verificadas como aplicadas en el entorno de despliegue; integrar antes de aplicar y verificar esas estructuras arriesga romper flujos E9. Los scripts siguen en `e9-paquete-migraciones-ssms.md`; no se ejecutó Azure SQL ni WorkOS.
- Las nuevas correcciones de CI son: fixture SQL aislado de recuperación para `CreditoFirmaSolicitud`; lista de roles de rutas E9 protegidas en las pruebas; detector AST de auditoría que evalúa ambas ramas del `with` condicional; `COLLATE DATABASE_DEFAULT` para `IdAgencia` de la migración histórica; y tabla común accesible para móvil para bajar duplicación Sonar. No se relajaron controles de permiso, auditoría ni CI.
- E9-09 #34, E9-10 #35 y E9-11 #36 permanecen abiertos: las rutas/servicios y pruebas locales están en PR #660/#223, pero faltan esquema desplegado y certificación financiera operativa; E9-11 además requiere aprobación institucional de parámetros antes de cargos reales. E9-08 #31 continúa abierto por conciliación histórica de asientos, migraciones aún no confirmadas y verificación operativa. E9-06 #30 y E9-07 #72 no se cierran: continúan los permisos WorkOS/documentales previamente registrados. No se reabrieron diagnósticos ya documentados.
- Issues E6 trabajadas ya figuran cerradas según el escaneo previo; no se repitió la certificación E6. El checkout principal frontend aún conserva su merge inconcluso de una rama muy atrasada, staged/unstaged/untracked preexistentes; quedó intacto para evitar incorporar cambios ajenos o romper el historial.



## Confirmacion del operador: paquete SQL de 15 bloques (7-dic-2026)

El operador confirmo que ejecuto manualmente por SSMS los 15 bloques del paquete actualizado en `CooperativaDB` y `SeguridadDB`. La fecha de recepcion de la confirmacion es 2026-12-07; no se especifico el timestamp exacto de ejecucion. Se registra como **ejecucion reportada por el operador**, no como comprobacion independiente de Azure: en esta actualizacion no se consulto Azure SQL y no se recibieron resultados posteriores. No volver a ejecutar estos 15 bloques.

El detalle, base destino, orden reportado y separacion con las ocho migraciones anteriores esta en [registro de migraciones confirmadas por el operador](e9-migraciones-confirmadas-operador-2026-12-07.md). El SQL completo y las consultas pre/post permanecen en [archivo de migraciones SSMS](e9-migraciones-pendientes-ssms.md) exclusivamente para trazabilidad; su encabezado indica no reejecutar. Los ocho bloques confirmados el 1-dic son independientes y no se incluyeron entre los 15.

Estado de ramas remotas `develop`: backend `b9bf6346615967a17fbee70cd310b431431c5be2`; frontend `60afe08a0b0a713057436f3f19e55879b45f1781`. Las seis issues E6 trabajadas (#2, #391, #393, #23, #394, #395) estan cerradas en GitHub; se conserva la evidencia anterior sin repetir suites completas. E9-06 #30, E9-07 #72, E9-10 #35 y E9-11 #36 estan abiertas. E9-08 #31 y E9-09 #34 siguen a cargo de Ronald; no modificar su logica.

No hay nuevo resultado de conciliacion del mayor ni verificacion de WorkOS en este corte. Mantener los jobs `CRE_VENCER_APROBACIONES`, `CRE_CUOTAS_VENCIDAS` y `CRE_MORA` inactivos. La ejecucion reportada de DDL no equivale a conciliacion financiera, certificacion de los flujos ni despliegue verificado.

## Actualizacion de continuidad - E9-11 consulta de mora (2026-12-07)

Se integro el detalle de mora por cuota y periodo para E9-11 #36. No se modificaron calculos, pagos, datos ni tareas compartidas; `CRE_CUOTAS_VENCIDAS`, `CRE_MORA` y `CRE_VENCER_APROBACIONES` siguen inactivas.

- Backend PR [#667](https://github.com/hugo-chicaiza/Banking-Platform/pull/667), merge commit `05b057b5d3d58f0d519177f65182acbd1062e288`. Agrega `GET /api/v1/creditos/{idCredito}/mora`, restringido a AUDITOR/CONTADOR/ADMIN, validando agencia mediante `_credito`, consulta de solo lectura, respuesta sin cache y campos de periodo, capital vencido, tasa, dias, recargo, estado y liquidacion. No requiere migracion.
- Frontend PR [#226](https://github.com/Djtv1304/banking-platform-front/pull/226), merge commit `05a49300f8b106e525c9f8e3016e3820fcf82dfa`. Agrega historial por cuota al seguimiento y Playwright con datos sinteticos.
- Backend: 6 pruebas dirigidas del endpoint; Ruff y formato. CI de PR: 7,462 passed, 613 skipped; la primera corrida detecto una ruta que faltaba en la matriz de roles, se incorporo el rol autorizado del endpoint y la segunda corrida quedo verde. SonarCloud y analisis de codigo pasaron.
- Frontend: Playwright dirigido 1 passed; ESLint y TypeScript pasaron. CI de develop post-merge completo: lint, tipos, Vitest, build, audit, Semgrep y Gitleaks pasaron. Preview Workers de PR paso.
- Backend develop desplegado por Actions en Azure App Service de desarrollo (run `47963242209`, exitoso). El intento de consultar OpenAPI sin identidad recibio HTTP 403; no se hizo una llamada autenticada, por lo que no se afirma certificacion HTTP de produccion ni smoke funcional autenticado. El workflow confirma el despliegue del paquete.
- Develop al corte: backend `05b057b5d3d58f0d519177f65182acbd1062e288`; frontend `05a49300f8b106e525c9f8e3016e3820fcf82dfa`.
- E9-11 #36 permanece abierta: faltan certificacion operativa de tareas y parametros institucionales. Sin migraciones nuevas.

E9-10 #35 permanece abierto. Inspeccion dirigida confirmo que el historial actual solo expone tipo/fecha desde `Credito.CreditoEvento`; el esquema no conserva estructuradamente actor, nivel de aprobacion, agencia, motivo ni cifras. SeguridadDB tiene bitacora con algunos de esos datos, pero `CreditoEvento` carece de clave estable de correlacion. Resolverlo requiere acordar y actualizar captura/correlacion en productores de aprobacion, desembolso y pago; desembolso/pago pertenecen al alcance de Ronald (#31/#34). No se fabrican campos ni se reporta AC1 como satisfecho.

E9-13 #421 no tiene un corte funcional seguro independiente: no existe tabla/registro de devengo, tarea o paso de cierre diario para devengo. La mora de #36 calcula recargo sobre cuotas vencidas, no interes ordinario. La issue tambien requiere umbral de cartera y mapeo contable confirmados, recuperacion de dias y transiciones de estado; no se activan tareas ni se crea logica parcial de asientos.

Los PR #667/#226 no cierran #36. No se modificaron #31/#34 ni se reejecutaron migraciones. Se mantienen los estados, limitaciones de WorkOS/documentos y confirmacion manual de las 15 migraciones registrados arriba.
