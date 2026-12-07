# Continuidad E9 — 3 de diciembre de 2026

## Estado y reglas para retomar

- No repetir la certificación de E6: sus correcciones están integradas y las evidencias anteriores se conservan en `diagnostico-issues-2026-11-23.md` y `E6-QA-local/continuidad-certificacion-e6-2026-12-03.md`.
- No crear ni modificar usuarios, roles, permisos, organizaciones o entornos WorkOS. No mapear permisos de otros dominios a aprobaciones de crédito.
- No ejecutar migraciones en Azure ni tocar sus datos. El paquete para SSMS está en [e9-paquete-migraciones-ssms.md](e9-paquete-migraciones-ssms.md).
- Mantener `CRE_VENCER_APROBACIONES` inactiva.
- Issues #30, #72 y #31 siguen abiertas. Ninguna se cierra solo por tener PR mergeados o pruebas controladas.

## E9-06 #30 — decisiones por nivel

Los PR backend [#614](https://github.com/hugo-chicaiza/Banking-Platform/pull/614) y frontend [#189](https://github.com/Djtv1304/banking-platform-front/pull/189) están integrados. La implementación conserva middleware WorkOS, permiso exacto `cre-solicitar:aprobar`, agencia, jerarquía, segregación y concurrencia. La certificación controlada previa cubrió los cuatro criterios con dependencias reales de autorización y laboratorio SQL Server/MongoDB aislado; el resultado incluía 102 pruebas dirigidas, concurrencia, rollback y recuperación.

La lectura WorkOS del 2026-12-03 está detallada en [e9-workos-staging.md](e9-workos-staging.md). `EnquoCoop` tiene 18 membresías activas y `Test Organization` no tiene membresías activas. `org-aprobador-credito` no tiene miembros y solo concede lectura/exportación de productos. No existe `cre-solicitar:aprobar`, `cre-documento` ni permiso de aprobación de crédito compatible. No se asignó ningún rol ni permiso. La ruta falla cerrada con 403 cuando el permiso no está presente; esto no causa errores de arranque o despliegue, pero no certifica operación real con un aprobador WorkOS y deja #30 abierta.

## E9-07 #72 — plan, documentos, garantías y seguro

Los PR base backend [#616](https://github.com/hugo-chicaiza/Banking-Platform/pull/616) y frontend [#190](https://github.com/Djtv1304/banking-platform-front/pull/190) están integrados. El PR backend [#643](https://github.com/hugo-chicaiza/Banking-Platform/pull/643) y frontend [#206](https://github.com/Djtv1304/banking-platform-front/pull/206) integraron la configuración de primas por rango y se preservaron.

El código versiona y verifica por SHA-256 los PDF del plan, conserva versiones previas descargables, guarda el consentimiento del seguro por huella de condiciones y versión aprobada, registra las copias firmadas o su referencia física y mantiene evidencias de garantía/seguro pendientes hasta una validación segregada. Las propuestas de pagaré y contrato siguen rotuladas `BORRADOR QA - SIN VALIDEZ`; no son documentos institucionales aprobados. La configuración de rangos es parametrizable; no se inventan porcentajes ni reglas monetarias.

En esta sesión se añadieron pruebas unitarias dirigidas para impedir que una huella de seguro modificada confirme el crédito y para verificar el vínculo del consentimiento a la versión del plan. Resultado de la línea backend: 13 pruebas dirigidas aprobadas; Ruff check y format aprobados. En frontend, Playwright aprobó la prueba sintética que invalida consentimiento al cambiar la simulación y envía la nueva huella. El código de confirmación está en la rama local `feat/e907-consentimiento` (backend `1faec55`, frontend `9c157a9`, además de pruebas locales sin commit); no se abrió otro PR ni se publicaron estos cambios.

Pendiente para certificación operativa: WorkOS no contiene `cre-documento` ni `cre-documento:validar`; no hay asignación compatible que pueda hacerse sin elevar privilegios cruzados. La ausencia mantiene las acciones bloqueadas. Validar una evidencia requiere además documento/fuente institucional verificable; la existencia de garante o una referencia sin validación no significa garantía constituida ni seguro aceptado. E9-08 debe permanecer bloqueado frente a requisitos sin validar.

## E9-08 #31 — desembolso y conciliación histórica

La rama backend local `feat/e908-desembolso` parte del merge de develop `24055d8`; integra el desembolso HTTP/SIS, contabilización multibanda, SOLCA una sola vez, retención cuando aplica, crédito, cuotas, comprobante/PDF, reverso mediante autorizador y reconstrucción histórica idempotente. El backend pasó 90 pruebas dirigidas después de integrar la configuración de seguros de #643. Playwright pasó un escenario sintético de interfaz; no representa integración monetaria real. El ensayo histórico sintético trató cuatro solicitudes dentro de una transacción aislada y la revirtió.

La consulta de conciliación no encontró aún asiento legible para los desembolsos históricos sintéticos (`ASIENTO_LEGADO_NO_LOCALIZADO`). No se deben inventar asientos ni trasladar saldos con DML; el mapeo y la conciliación deben validarse contra el mayor institucional y aplicar el mecanismo oficial E2-01. El merge de E9-08 sigue bloqueado hasta ejecutar/verificar el paquete SQL compatible y completar esa conciliación. No se ha hecho push ni se ha creado PR para esta rama en esta sesión.

## Migraciones y evidencia del laboratorio

El paquete SSMS tiene ocho scripts en el orden documentado: `1700`, `1710`, `1720`, `1730`, `1731` (SeguridadDB), `1740`, `1750` y `1751`; los dos últimos pertenecen a CooperativaDB. Los ocho bloques del documento se cotejaron contra sus scripts versionados y coinciden. No se ejecutó DDL en Azure. Las repeticiones de `1750`/`1751` aprobadas en esta sesión fueron únicamente contra el SQL Server local aislado; no prueban el esquema compartido.

Las pruebas de consentimiento/evidencia en local no certifican WorkOS real, el mayor contable de Azure, la validez institucional de documentos, la constitución de garantías ni la aceptación de pólizas. No afirmar CI, SonarCloud o despliegues para las ramas locales no publicadas.

## E9-09 a E9-15 — dependencias funcionales revisadas

Esta revisión se hizo sobre `origin/develop` (`ba95342`) y los contratos GitHub de #34, #35, #36, #37, #421 y #422. No se volvió a consultar WorkOS ni a diagnosticar la conciliación histórica de #31.

- **E9-09 #34, cobro de cuota:** en develop no están las rutas `POST /creditos/{idCredito}/pagos` ni `POST /caja/jornadas/{id}/pagos-credito`, ni un servicio que aplique pagos a `CreditoCuotaPago`. El laboratorio local sí contiene `CreditoCuotaPago`, `CreditoCuotaMora` y columnas de pago acumulado; esto demuestra esquema en ese laboratorio, no un flujo operativo en develop. El contrato también depende del crédito creado y enlazado por E9-08 y del pago de ventanilla E7-04. No hay implementación que pueda cerrarse sin desarrollar el flujo financiero.
- **E9-10 #35, seguimiento y liquidación:** develop ofrece consultas de planes por `IdSolicitud`, pero no las rutas de crédito por `IdCredito`, sus cuotas/pagos/mora/eventos ni la liquidación a una fecha del contrato. Requiere el identificador y las relaciones de `Credito.Credito` de E9-08, aún no integrados en develop. La liquidación depende además de saldos de pago y mora coherentes con E9-09/E9-11.
- **E9-11 #36, mora y vencimiento:** el módulo `Backend/app/modules/creditos/vencimiento.py` implementa únicamente el vencimiento de aprobaciones no desembolsadas. No existen los ejecutores `CRE_CUOTAS_VENCIDAS` ni `CRE_MORA`. `Condiciones.dias_gracia_mora` existe en la configuración E9-01; los rangos `recargos` están versionados como `PorConfirmar=1`, así que no se deben aplicar como política real hasta su aprobación. La migración 202612020930 registra únicamente `CRE_VENCER_APROBACIONES`; esa tarea debe permanecer inactiva. Las dos tareas faltantes dependen del crédito de E9-08 y de que E9-09 mantenga actualizado el capital pagado.
- **E9-12 #37:** depende de cobros E9-09 para distinguir capital vencido de capital prepagable, de liquidación a fecha de E9-10 y de guardar la nueva versión PDF con E9-07; no se encontraron operaciones `AbonoCapital` o `Cancelacion` integradas en develop.
- **E9-13 #421:** no hay proceso `CRE_DEVENGO`, entidad de devengo por crédito/fecha ni cambios de estado de cartera. Depende del estado de mora de E9-11 y del crédito enlazado por E9-08.
- **E9-14 #422:** no hay cálculo mensual de calificación/provisión ni barrera del cierre mensual que compruebe esos resultados. Depende de E9-13; los rangos de categorías siguen marcados por confirmar, por lo que no se inferirán porcentajes.
- **E9-15 #71:** no hay flujo de refinanciación/reestructuración. Depende de abonos/liquidación E9-12, devengo E9-13 y decisiones por nivel E9-06.
- **E9-16 #423, débito automático:** depende del pago de cuota E9-09 (#34); no se debe automatizar un débito antes de tener el mismo núcleo de pagos, idempotencia, contabilización y reverso probado.
- **E9-17 #424, listado de cartera:** depende de devengo/estado de cartera E9-13 (#421) y del motor de reportes E8-03 (#414); sus totales deben conciliar con los auxiliares contables, así que un reporte aislado no cumple el contrato.

El inventario actual de issues abiertas no muestra otra historia E9 posterior que pueda completarse con solo la funcionalidad ya integrada en develop. E9-16 y E9-17 también quedan en la cadena indicada. Los objetos contables y de cuotas del laboratorio permiten pruebas sintéticas futuras, pero no sustituyen las migraciones y flujos de negocio que faltan en develop. No se habilitó ni se ejecutó ninguna tarea E9-11 en una base compartida.


## Avance local E9-09/E9-10 - 2026-12-03

Rama backend local: feat/e9-integracion-local. Rama frontend local: feat/e9-integracion-local, en worktree Banking-E908-Frontend/Banking-E9-Integracion-Frontend. Las ramas de origen y develop remoto no se modificaron.

E9-09: se implementaron el distribuidor Decimal por cuota y rubro, POST /creditos/{idCredito}/pagos sobre el nucleo transaccional SIS, idempotencia, validacion de titular/agencia, asignaciones de mora por pago, contabilizacion de CARTERA por bandas y migraciones 202612031800/1801. Se corrigio el origen de plantilla CREDITOS a CREDITO despues de probar el CHECK real del laboratorio. Se conserva el historial en CreditoEvento y en el nucleo/auditoria del movimiento. La API exige el permiso efectivo cre-pago ademas del rol CAJERO; el cambio local del catalogo de roles no otorga el permiso en WorkOS. Debe permanecer fail-closed si el claim no existe.

E9-10: se agregaron GET /creditos/{idCredito}/seguimiento y GET /creditos/{idCredito}/liquidacion?fechaCorte. Las consultas se limitan por agencia, separan pagos reversados y exponen el exigible vencido sin presentar interes futuro como cancelacion anticipada. No se formula una cotizacion oficial de pago total porque aun falta la regla de devengo/cancelacion de E9-13/E9-12.

Pruebas backend: 95 pruebas unitarias de credito pasaron; Ruff y Pyright dirigidos pasaron; OpenAPI registro los tres operationId. Ambas migraciones se ensayaron dos veces consecutivas dentro de transacciones revertidas en CooperativaDB_E7_Actual_Lab y SeguridadDB_E7_Actual_Lab. Cinco consultas SQL de seguimiento/liquidacion compilaron y ejecutaron con IdCredito inexistente dentro de la misma prueba revertida. Esto valida esquema y sintaxis, no un recorrido con credito sintetico ni contabilizacion real.

Frontend: se integraron localmente las ramas E9-07 consentimiento y E9-08 desembolso. Se agregaron vistas de pago y seguimiento con control por rol. TypeScript, ESLint dirigido y 54 pruebas de navegacion pasaron. No se ejecuto Playwright de los nuevos flujos.

Pendientes funcionales concretos: la ruta HTTP de reverso E9-09 no se expuso; ReversoPago solo es un callback interno y aun falta cerrar el caso de pago total con garantia liberada sin reabrir el credito dejando colateral sin retener. El cobro no se integro todavia a POST /caja/jornadas/{id}/pagos-credito y el cierre de jornada E7-04. Las cuentas contables de SEGUROS/IMPUESTOS requieren configuracion aprobada; el pago falla cerrado si faltan. Faltan recorridos HTTP con datos sinteticos persistidos y comprobacion del asiento contra la matriz real del producto. Las migraciones 1800 y 1801 no estan aplicadas en Azure y no se debe desplegar el codigo antes de aplicarlas.

No hay PR, CI, SonarCloud, despliegue, issue cerrada o merge remoto de E9-09/E9-10.


Validacion adicional: 95 pruebas unitarias del modulo de creditos, Ruff y Pyright pasan. La suite frontend completa paso 168 archivos/1587 tests, npm run typecheck, npm run build y ESLint localizado pasaron. La suite general de Backend y el conjunto tests/unit se detuvieron tras quedarse esperando una solicitud de loopback; sus resultados son incompletos y no se declaran aprobados. El lint global del frontend tambien quedo esperando sin salida; ESLint dirigido si termino correctamente.

## Consolidacion local E9 - 2026-12-07

Se recupero la capacidad de ejecutar procesos locales. Los worktrees existentes se conservaron. `origin/develop` se actualizo en ambos repositorios. E6 no se volvio a diagnosticar: los PR E6 anteriores ya estan integrados segun las evidencias existentes.

Los PR E9-06 #614/#189, E9-07 #616/#190 y #643/#206, y el PR de vencimiento de aprobaciones #617 ya aparecen mergeados en sus respectivos `develop`. CI/SonarCloud de #614/#616 y CI/SonarCloud/Workers Builds de #189/#190 aparecen aprobados; la tarea `CRE_VENCER_APROBACIONES` continua sujeta a la regla previa de permanecer inactiva.

La rama local `feat/e9-integracion-local` de backend conserva los commits E9-08/E9-09/E9-10 anteriores y los cambios de reverso de pago y tareas E9-11. Ruff paso; Pyright dirigido paso con cero errores; las pruebas dirigidas de pagos, TRX-03, mora, vencimiento y tareas pasaron: 66 pruebas. No se repitieron las 95 pruebas anteriores ni la suite general. No hubo conexion SQL local disponible para validar estos dos scripts nuevos; no se ejecutaron en Azure.

El reverso de pagos se expone por el mecanismo existente de TRX-03, conservando supervisor, agencia, separacion de funciones, validacion de pagos posteriores y proteccion de retenciones/garantias ya liberadas. La mora diaria utiliza la tasa aprobada vigente y el recargo regulatorio configurado; no crea cargos con parametros no confirmados. `CRE_CUOTAS_VENCIDAS` y `CRE_MORA` se registran inactivas y sin ejecucion manual. No se activo ni modifico `CRE_VENCER_APROBACIONES`.

La rama local E9 de frontend ya se integro localmente con el `origin/develop` actualizado. Se resolvieron los conflictos de `playwright.config.ts` y `src/app/navigation/navigation.test.ts` manteniendo los modos de idioma, depositos, situacion/desembolso y las entradas de cartera autorizadas; la matriz de menu no concede alertas al rol AUDITOR. Vitest dirigido de navegacion y credito paso 54/54. Falta concluir el commit de merge, ejecutar build y publicar el PR.

Los bloques 11 y 12 del [paquete SQL](e9-paquete-migraciones-ssms.md) coinciden exactamente con sus migraciones versionadas. Orden: ejecutar primero los bloques anteriores que no esten ya aplicados, luego #9 `202612031800_e909_pagos` en CooperativaDB, #10 `202612031801_e909_pagos` en SeguridadDB, #11 `202612041000_e911_cuotas_vencidas` en SeguridadDB y #12 `202612041001_e911_mora_idempotencia` en CooperativaDB. No repetir migraciones que ya fueron confirmadas; usar sus consultas previas/posteriores de solo lectura. Los bloques 9-12 siguen pendientes de aplicacion/confirmacion en el despliegue y bloquean el merge/despliegue de los flujos que dependen de ellos. Los bloques 11 y 12 no activan tareas ni cambian registros de cartera.

E9-09 #34 y E9-10 #35 tienen ahora implementaciones locales de pagos, seguimiento y liquidacion; aun requieren aplicar/verificar sus migraciones y recorrido financiero persistido integrado a caja antes del merge. E9-11 #36 tiene calculo puro y ejecutores locales, pero permanece incompleta hasta certificar persistencia SQL, parametros institucionales y tareas; #30, #72 y #31 conservan los bloqueos WorkOS/documentales/conciliacion ya documentados, sin repetir su diagnostico. Ninguna issue se cierra por estos cambios locales.

Estado de publicacion al actualizar este documento: las ramas de integracion no se han empujado y no hay PR nuevo para E9-08 a E9-11. No declarar merge, despliegue o certificacion operativa para estos cambios hasta que CI/SonarCloud y las dependencias de esquema esten verificadas. El checkout principal del frontend conserva su merge pendiente y cambios ajenos a esta rama; no se modifico ni se descarto.

## Consolidaci�n E9 posterior � 2026-12-07

**Actualizaci�n que sustituye al estado de publicaci�n indicado en el apartado anterior.** Se recuper� y public� la rama de integraci�n local sin tocar los cambios no relacionados del checkout principal frontend ni los archivos locales de documentaci�n privados/no versionados.

- Backend PR [#660](https://github.com/hugo-chicaiza/Banking-Platform/pull/660), rama `feat/e9-integracion-local`, base develop `d832926`, HEAD `79d69de`. Incluye el acumulado E9-08 a E9-11 local y las correcciones de mora/reverso, pruebas y migraci�n hist�rica. Ruff/format y Pyright pasan; validaci�n dirigida de pagos, mora, vencimientos y consentimiento: 32 passed, 1 skipped. Las validaciones que inicialmente fallaron en CI se corrigieron y sus pruebas dirigidas pasan (83 pruebas combinadas de autorizaci�n, auditor�a transaccional e intercalaci�n); CI del nuevo HEAD todav�a estaba ejecut�ndose al actualizar este documento. SonarCloud, concurrencia SQL y matriz contable del �ltimo run aparecen aprobados; la aplicaci�n de migraciones en copia fue omitida por workflow no configurado.
- Frontend PR [#223](https://github.com/Djtv1304/banking-platform-front/pull/223), rama `feat/e9-integracion-local`, base develop `a112199`, HEAD `d7e9408`. Integra navegaci�n y pantallas E9-08 a E9-10, manteniendo cambios recientes de develop. El build y 54 pruebas Vitest pasan; Playwright dirigido para desembolso simulado pas� antes de extraer la tabla com�n. SonarCloud pasa tras reducir duplicaci�n por `TablaCredito`; lint de GitHub se�al� imports relativos, corregidos usando alias absoluto. CI, Semgrep y preview de Cloudflare del nuevo HEAD segu�an en ejecuci�n al registrar este estado.
- No se hizo merge ni despliegue de estos PR. Aunque el c�digo se public�, sus checks de nuevo HEAD a�n est�n en proceso y las migraciones #9�#12 del paquete SSMS no est�n verificadas como aplicadas en el entorno de despliegue; integrar antes de aplicar y verificar esas estructuras arriesga romper flujos E9. Los scripts siguen en `e9-paquete-migraciones-ssms.md`; no se ejecut� Azure SQL ni WorkOS.
- Las nuevas correcciones de CI son: fixture SQL aislado de recuperaci�n para `CreditoFirmaSolicitud`; lista de roles de rutas E9 protegidas en las pruebas; detector AST de auditor�a que eval�a ambas ramas del `with` condicional; `COLLATE DATABASE_DEFAULT` para `IdAgencia` de la migraci�n hist�rica; y tabla com�n accesible para m�vil para bajar duplicaci�n Sonar. No se relajaron controles de permiso, auditor�a ni CI.
- E9-09 #34, E9-10 #35 y E9-11 #36 permanecen abiertos: las rutas/servicios y pruebas locales est�n en PR #660/#223, pero faltan esquema desplegado y certificaci�n financiera operativa; E9-11 adem�s requiere aprobaci�n institucional de par�metros antes de cargos reales. E9-08 #31 contin�a abierto por conciliaci�n hist�rica de asientos, migraciones a�n no confirmadas y verificaci�n operativa. E9-06 #30 y E9-07 #72 no se cierran: contin�an los permisos WorkOS/documentales previamente registrados. No se reabrieron diagn�sticos ya documentados.
- Issues E6 trabajadas ya figuran cerradas seg�n el escaneo previo; no se repiti� la certificaci�n E6. El checkout principal frontend a�n conserva su merge inconcluso de una rama muy atrasada, staged/unstaged/untracked preexistentes; qued� intacto para evitar incorporar cambios ajenos o romper el historial.
