# E7 · Matriz de habilitación

Estado al 12-12-2026, contra `origin/develop` `f02df858`.

Fuentes de esta matriz:
- el código de `develop` y de las ramas locales;
- las pruebas en bases locales desechables;
- las ejecuciones públicas de GitHub Actions;
- **la ejecución en Azure (12-12-2026)** de los dos verificadores de solo lectura, informada por la responsable:
  - `scripts/sql/verificacion/e7_habilitacion_cooperativa.sql` (CooperativaDB);
  - `scripts/sql/verificacion/e7_e008_verificacion_seguridad.sql` (SeguridadDB).

### Evidencia de Azure

| Control | Resultado en Azure | Lectura |
| --- | --- | --- |
| CooperativaDB · migraciones | 17 de 20 aplicadas | Faltan solo E7-10 (B2) y E0-08 (C1). E6-09 está aplicada |
| CooperativaDB · banderas | Todas las de ventanilla apagadas | Ninguna historia está habilitada |
| CooperativaDB · plantillas | `APORTE_CERTIFICADO` y `APORTE_REDENCION_CAJA` vigentes | La plantilla de E7-10 ya no bloquea |
| CooperativaDB · `CAJA_RETIRO` | Falta en la primera ejecución | **Falso positivo del verificador**: el retiro usa la plantilla de la familia `RET_EFECTIVO_CAJA`; `CAJA_RETIRO` es el tipo de asiento del catálogo VENT. Con el verificador corregido, `RET_EFECTIVO_CAJA`, `CAJA_DEPOSITO`, `APORTE_CERTIFICADO` y `APORTE_REDENCION_CAJA` están vigentes, y los 17 controles anteriores siguen correctos |
| CooperativaDB · parámetros | Aportes y redenciones con 5 % | Configurados |
| CooperativaDB · parámetros | Apertura, origen de fondos, series, horarios e impuestos sin valor | Configuración institucional pendiente |
| SeguridadDB · objetos de E0-08 | Los 9 presentes | Correcto |
| SeguridadDB · catálogo de aprobaciones | 5 correctas; `SEG-USUARIO-ROLES` falta | No es un error del código: no se aplicó la migración opcional de E1-04 `202611240900_e104_roles_aprobacion`. **No bloquea E7** |
| SeguridadDB · eventos | Todos activos salvo `CAJ_APORTE` y `CAJ_PAGO_REDENCION` | Los crea B1 (E7-10) |
| SeguridadDB · tareas | Activas; última ejecución exitosa | Correcto |
| SeguridadDB · resultados 5 a 8 | Vacíos | No hay solicitudes `Aprobada` ni con reintentos |
| SeguridadDB · resultado 9 | 5 `Fallida` con `SOLICITUD_DESACTUALIZADA` (1 `PAR-EDITAR`, 3 `PRD-CONDICION`, 1 `PRD-NUMERACION`) | Cierre normal: el objeto cambió antes de aplicarse; ninguna se aplicó. No requieren acción |

## Columnas

- **Impl.:** el backend cumple los criterios del issue.
- **Valid. local:** pruebas unitarias y SQL en verde sobre bases locales.
- **En develop:** el código está en `origin/develop`.
- **Desplegada:** el despliegue tiene el código. El último despliegue exitoso de `backend-dev2` fue en `c2c50716`; después de ese commit, `develop` solo trae cambios de CI. El workflow `backend (desarrollo)` falló en ese mismo commit.
- **Migrada:** las migraciones de la historia están en Azure. Se verifica con el resultado 1 de la verificación de CooperativaDB.
- **Habilitada:** la bandera está en `'true'` y el catálogo VENT en `Permitido=1`. Se verifica con los resultados 2 y 3.
- **Certificada:** hay evidencia de QA funcional en el ambiente. Hoy no existe para ninguna historia.
- **Bloqueo:** lo que falta y no depende del backend de esta historia.

## Matriz

| Historia | Impl. | Valid. local | En develop | Desplegada | Migrada | Habilitada | Certificada | Bloqueo |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E7-01 #401 Núcleo | Sí | Sí | Sí | Sí | Sí | No (banderas apagadas) | No | `Permitido=1` por tipo en VENT |
| E7-02 #51 Jornada y dotación | Sí | Sí | Sí | Sí | Sí | No | No | **Parámetros de horario sin valor**; `FUNCION_CAJA_HORARIO` |
| E7-03 #60 Depósito | Sí | Sí | Sí | Sí | Sí | No | No | **Parámetros de apertura, origen de fondos y series sin valor**; `FUNCION_CAJA_DEPOSITO`; QA |
| E7-04 #61 Retiro | Sí | Sí | Sí | Sí | Sí | No | No | `FUNCION_CAJA_RETIRO`; desglose desde el frontend |
| E7-05 #402 Comisiones | Sí | Sí | Sí | Sí | Sí | No (impuesto apagado) | No | **Parámetros de impuesto sin valor; Contabilidad D-18**; asociaciones E1-12 |
| E7-06 #403 Autorización por monto | Sí | Sí, también con E0-08 | Sí | Sí | Sí | No | No | Pantalla de espera en el frontend; **E0-08** |
| E7-07 #404 Comprobante | Sí | Sí | Sí | Sí | Sí | No | No | Permiso `trx-comprobante` |
| E7-08 #405 Reverso | Sí | Sí, también con E0-08 | Parcial: el aporte y el comprobante del reverso están en la rama E7-10 | Parcial | Sí (lo de `develop`) | No | No | **E0-08** y **E7-10** integradas y migradas; permisos `trx-reversar` y `trx-aprobar-reverso` |
| E7-09 #53 Cuadre y cierre | Sí | Sí | Sí | Sí | Sí | No | No | Texto de #53 con `299005` |
| E7-10 #406 Aporte y redención | Sí | Sí, también la carrera con E0-08 | **No** | No | **No** (B1, B2) | No | No | Integrar la rama; B1, B2 y script D; confirmar la hoja `3103`; E0-08. Plantillas y parámetros ya vigentes |
| E7-11 #407 Transferencia interna | Sí | Sí (2 pruebas HTTP dependen del día contable del laboratorio) | Sí | Sí | Sí | No | No | Fila VENT `Transferencia_Enviada`; pantalla en el frontend |
| E7-12 #408 Consulta y fin de día | Sí, salvo el punto interbancario | Sí | Sí | Sí | Sí; los índices fuera del repositorio no se verifican | No | No | Punto interbancario: E7-14 |
| E7-13 #63 Bóveda | Sí | Sí | Sí, salvo la corrección de código (`fix/e7-13`) | Parcial | Sí | No | No | Contrapartidas de provisión y excedente |
| E7-14 #409 Interbancaria enviada | No | — | No | No | — | No | No | **Contabilidad I01 a I03** |
| E7-15 #410 Interbancarias recibidas | No | — | No | No | — | No | No | E7-14; **Contabilidad I04 a I06** |
| E7-16 #411 Retención judicial | No | — | No | No | — | No | No | **Contabilidad** `CUENTAS_RETENCION_PAGO` |
| E7-17 #64 Arqueo | Sí | Sí | Sí | Sí | Sí | No | No | **Paquete ARQUEO** de Contabilidad (resultado 4); acuerdo con Bóveda |
| E7-18 | No aplica: no hay issue con alcance de backend | | | | | | | |

Las etiquetas A, B, C y D remiten al [paquete de migraciones](E7-paquete-migraciones-ssms.md).

## Trazabilidad

| Historia | Issue | Rama o PR | Commits | Evidencia |
| --- | --- | --- | --- | --- |
| E7-08, E7-10 | #405, #406 | `feat/e7-10-aporte-ventanilla`, sin PR | `a86a0b95`, `cd564faf` | `test_e710_sql_local.py`, `test_e708_*`, verificadores `e710_*` |
| E7-13 | #63 | `fix/e7-13-boveda-sin-efectivo`, sin PR | `3eb318f5` | Pruebas unitarias de bóveda |
| E0-08 | — (decisión: sin incidencia) | `fix/e0-08-rechazo-definitivo-diferido` (sobre E7-10), sin PR | `590bacad` + seguimiento | `test_e008_rechazo_definitivo.py` (46), `test_e008_rechazo_definitivo_sql_local.py` (12) |
| Auditoría | — | `audit/e7-cierre`, sin PR | `3788122c`, `b1602d40` | Esta matriz, el paquete y los dos verificadores |
| Resto | Ver la matriz | Integrados en `develop` | — | Pruebas en `Backend/tests` |

Todas las ramas salen de `f02df858` y ninguna está atrasada. No se publicó ninguna rama.

## Avance real

**Método.** El avance es la suma de las horas planificadas en cada issue: BE+DB, FE y QA, 857 h en total. Una historia cuenta en una dimensión solo si cumple por completo esa dimensión. No se cuentan avances parciales. E7-18 queda fuera.

| Dimensión | Horas | % |
| --- | --- | --- |
| Backend implementado y validado en local | 342 / 430 | 79,5 % |
| Backend en `develop` | 298 / 430 | 69,3 % (79,5 % tras integrar E7-10 y E7-13) |
| Frontend completo | 192 / 306 | 62,7 % |
| Implementación total, BE+FE | 534 / 736 | 72,6 % |
| Issues cerrados (#401, #51, #61, #404, #53, #408) | 341 / 857 | 39,8 % |
| Migración en Azure de lo integrado en `develop` | 17 / 20 controles | 100 % de lo integrado; faltan E7-10 y E0-08 |
| Disponibilidad operativa (habilitada en Azure) | Banderas apagadas | 0 % |
| Certificación funcional (QA) | Sin evidencia | 0 % |

### Estado de cierre

- **Ya cerradas:** E7-01, E7-02, E7-04, E7-07, E7-09, E7-12.
- **Pueden cerrarse cuando haya migración, habilitación y QA en el ambiente:** E7-03, E7-06, E7-11. El backend de estas historias está completo.
- **Siguen abiertas por integración:**
  - E7-08: necesita E7-10 y E0-08.
  - E7-10: rama sin integrar y plantillas contables.
  - E7-13: corrección de código sin integrar.
- **Siguen abiertas por Contabilidad:**
  - E7-05: solo el impuesto.
  - E7-17: ARQUEO.
  - E7-14, E7-15 y E7-16: además, no están implementadas.

Ninguna historia se declara terminada mientras dependa de configuración, integración, aprobación institucional o certificación.

## Orden de integración

1. `fix/e7-13-boveda-sin-efectivo`: es independiente.
2. `feat/e7-10-aporte-ventanilla`.
3. `fix/e0-08-rechazo-definitivo-diferido`, rebasada sobre E7-10. Esta rama trae dos cambios ligados a E7-10:
   - adapta la prueba de carrera de `test_e710_sql_local.py`, que hoy afirma el comportamiento anterior;
   - marca el hallazgo E0-08 como resuelto.
4. `audit/e7-cierre`, al final, con los hashes recalculados.

La única coincidencia textual entre las ramas está en `tests/unit/test_autorizacion.py`. Las líneas son distintas y la mezcla de tres vías es limpia.

**Alternativa:** integrar E0-08 antes que E7-10. En ese caso, E7-10 adapta su propia prueba de carrera.

## Pasos para completar la habilitación

1. Revisar e integrar los PR en el orden anterior. Los PR los crea la responsable del repositorio.
2. Desplegar el backend desde `develop` y confirmar que el workflow quedó en verde.
3. ~~Ejecutar los dos verificadores~~: hecho el 12-12-2026, incluida la nueva ejecución del verificador corregido (evidencia arriba).
4. Aplicar en SSMS solo lo que falta: B1, B2 y C1 del [paquete](E7-paquete-migraciones-ssms.md). El grupo A ya está aplicado.
5. Ejecutar `configurar_e710_aportes.sql` en CooperativaDB.
6. Contabilidad: las plantillas de E7-10 ya están vigentes. Siguen pendientes D-18 (impuesto), ARQUEO e interbancarias. Ver [decisiones contables](E7-decisiones-contables-pendientes.md).
7. Cargar por la API de parámetros, con su aprobación `PAR-EDITAR`, los valores que faltan: apertura, origen de fondos, series, horarios e impuestos. Además: montos máximos, límites de bóveda, asociaciones de comisión y permisos por rol.
8. Encender, una por una, `Permitido=1` y cada bandera, en este orden: depósito y retiro → horario → transferencia interna → reverso → aporte.
   - El reverso y el aporte se encienden solo con E0-08 desplegado.
9. Repetir los verificadores. Hoy no hay solicitudes detenidas; si el resultado 8 de SeguridadDB devuelve filas, se cierran con `cerrar-fallida`.
10. Hacer QA funcional por historia y adjuntar la evidencia. Recién entonces marcar **Certificada** y cerrar el issue.
