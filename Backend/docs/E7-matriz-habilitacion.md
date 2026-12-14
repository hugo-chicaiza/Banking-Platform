# E7 · Matriz de habilitación

Estado al 12-12-2026, contra `origin/develop` `5a7a970a`: E7-13 (#713), E7-10 (#715) y E0-08 (#717) integradas y desplegadas.

Fuentes de esta matriz:
- el código de `develop` y de las ramas locales;
- las pruebas en bases locales desechables;
- las ejecuciones públicas de GitHub Actions;
- **las ejecuciones en Azure (12-12-2026)** de los dos verificadores de solo lectura, informadas por la responsable. La última fue después de desplegar E0-08:
  - `scripts/sql/verificacion/e7_habilitacion_cooperativa.sql` (CooperativaDB);
  - `scripts/sql/verificacion/e7_e008_verificacion_seguridad.sql` (SeguridadDB).

### Evidencia de Azure (última ejecución)

| Control | Resultado en Azure | Lectura |
| --- | --- | --- |
| CooperativaDB · migraciones e índices | 20 de 20 | Grupos A, B y C del paquete aplicados, incluidas E7-10 y E0-08 |
| CooperativaDB · tope de E0-08 | `APR_MAX_INTENTOS_RECUPERACION` activo con valor 10 | Lo usa el backend desplegado de E0-08 |
| CooperativaDB · banderas | Las siete banderas funcionales en `false` | Ninguna historia está habilitada |
| CooperativaDB · plantillas | `CAJA_DEPOSITO`, `RET_EFECTIVO_CAJA`, `APORTE_CERTIFICADO` y `APORTE_REDENCION_CAJA` vigentes | Las plantillas de ventanilla y de aportes no bloquean |
| CooperativaDB · VENT | Aportes y redenciones sin configurar | Falta `configurar_e710_aportes.sql` y `Permitido=1` |
| CooperativaDB · parámetros | Aportes y redenciones con 5 %; apertura, origen de fondos, series, horarios e impuestos sin valor | Configuración institucional pendiente |
| SeguridadDB · objetos de E0-08 | 9 de 9 | Correcto |
| SeguridadDB · catálogo de aprobaciones | 5 operaciones de E7 correctas; `SEG-USUARIO-ROLES` falta | Es la migración opcional de E1-04 `202611240900_e104_roles_aprobacion`. **No bloquea E7** |
| SeguridadDB · eventos | 23 de 23 activos | Incluye `CAJ_APORTE` y `CAJ_PAGO_REDENCION` de E7-10 |
| SeguridadDB · tareas | `APR_AUD_RELEVO`, `APR_RECUPERACION` y `APR_RESUMEN_ANTIGUAS` con ejecuciones exitosas hacia las 17:11:50 UTC, después del despliegue de E0-08 | El backend nuevo ejecuta la recuperación sin errores |
| SeguridadDB · resultados 5 a 8 | Vacíos | No hay solicitudes `Aprobada`, ni con reintentos, ni atascadas |
| SeguridadDB · resultado 9 | Solo los 5 `Fallida` históricos con `SOLICITUD_DESACTUALIZADA` (1 `PAR-EDITAR`, 3 `PRD-CONDICION`, 1 `PRD-NUMERACION`) | Rechazos normales anteriores al despliegue; ninguno se aplicó. No requieren acción. Sin solicitudes atascadas nuevas |

Historial: en la primera ejecución, `CAJA_RETIRO` apareció como faltante. Era un **falso positivo del verificador**: el retiro usa la plantilla de la familia `RET_EFECTIVO_CAJA` y `CAJA_RETIRO` es el tipo de asiento del catálogo VENT. El verificador se corrigió y la nueva ejecución lo confirmó.

## Columnas

- **Impl.:** el backend cumple los criterios del issue.
- **Valid. local:** pruebas unitarias y SQL en verde sobre bases locales.
- **En develop:** el código está en `origin/develop`.
- **Desplegada:** el despliegue tiene el código. Según la responsable, `develop` `5a7a970a` está desplegado, con E7-13 (#713), E7-10 (#715) y E0-08 (#717).
- **Migrada:** las migraciones de la historia están en Azure. Se verifica con el resultado 1 de la verificación de CooperativaDB; hoy están las 20.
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
| E7-06 #403 Autorización por monto | Sí | Sí, también con E0-08 | Sí | Sí | Sí | No | No | Pantalla de espera en el frontend; permiso `caja:aprobar-monetaria`; límites VENT |
| E7-07 #404 Comprobante | Sí | Sí | Sí | Sí | Sí | No | No | Permiso `trx-comprobante` |
| E7-08 #405 Reverso | Sí | Sí, también con E0-08 | Sí (el aporte y el comprobante llegaron con #715) | Sí | Sí | No | No | Permisos `trx-reversar` y `trx-aprobar-reverso`; encender `FUNCION_TRANSACCION_REVERSO` (E0-08 ya desplegada) |
| E7-09 #53 Cuadre y cierre | Sí | Sí | Sí | Sí | Sí | No | No | Texto de #53 con `299005` |
| E7-10 #406 Aporte y redención | Sí | Sí, también la carrera con E0-08 | Sí (#715) | Sí | Sí (B1, B2) | No | No | Configuración VENT (script D, códigos D8 y mecanismo D10 para `Permitido=1`); confirmar la hoja `3103` (D9). Plantillas, parámetros y E0-08 ya listos |
| E7-11 #407 Transferencia interna | Sí | Sí (2 pruebas HTTP dependen del día contable del laboratorio) | Sí | Sí | Sí | No | No | Fila VENT `Transferencia_Enviada`; pantalla en el frontend |
| E7-12 #408 Consulta y fin de día | Sí; envío y conciliaciones interbancarias en rama local | Sí | Parcial | Parcial | Sí; los índices fuera del repositorio no se verifican | No | No | Los puntos interbancarios requieren E7-14/E7-15 y configuración de corte y auxiliares |
| E7-13 #63 Bóveda | Sí | Sí | Sí (#713) | Sí | Sí | No | No | Contrapartidas de provisión y excedente |
| E7-14 #409 Interbancaria enviada | Ciclo y conciliación en rama local, auditados en fase 6 | Sí, con datos sintéticos | No | No | Solo laboratorio | No | No | **I01–I03, auxiliar, convenio, cortes, catálogos, WorkOS y comisiones**. [Criterios y evidencia](E7-interbancarias-fase6.md) |
| E7-15 #410 Interbancarias recibidas | Circuito y conciliación en rama local, auditados y optimizados en fase 6 | Datos sintéticos | No | No | Solo laboratorio | No | No | **Contabilidad I04–I06**, auxiliar ratificado, permisos efectivos y límite operativo. [Criterios y rendimiento](E7-interbancarias-fase6.md) |
| E7-16 #411 Retención judicial | No | — | No | No | — | No | No | **Contabilidad** `CUENTAS_RETENCION_PAGO` |
| E7-17 #64 Arqueo | **Parcial: no cumple los criterios 1 a 3** | Solo el flujo actual | Parcial | Parcial | Sí | No | No | **Corrección de backend:** testigo distinto, aprobación de un tercero antes del ajuste y 403 al contador o testigo (hoy el ajuste se aplica al registrar y BOV06 está obsoleta). Después, el paquete ARQUEO de Contabilidad y el acuerdo con Bóveda |
| E7-18 | No aplica: no hay issue con alcance de backend | | | | | | | |

Las etiquetas A, B, C y D remiten al [paquete de migraciones](E7-paquete-migraciones-ssms.md).

## Trazabilidad

| Historia | Issue | Rama o PR | Commits | Evidencia |
| --- | --- | --- | --- | --- |
| E7-08, E7-10 | #405, #406 | `feat/e7-10-aporte-ventanilla`, PR #715 integrado | `a86a0b95`, `cd564faf` (merge `8ab4c49a`) | `test_e710_sql_local.py`, `test_e708_*`, verificadores `e710_*` |
| E7-13 | #63 | `fix/e7-13-boveda-sin-efectivo`, PR #713 integrado (squash) | `3eb318f5` → `37c4d217` | Pruebas unitarias de bóveda |
| E0-08 | — (decisión: sin incidencia) | `fix/e0-08-rechazo-definitivo-diferido`, PR #717 integrado (merge `5a7a970a`) | `590bacad`, `f5c8ba77` | `test_e008_rechazo_definitivo.py` (46), `test_e008_rechazo_definitivo_sql_local.py` (12), 36 regresiones SQL sobre `develop` + E0-08 |
| Auditoría | — | `audit/e7-cierre` | `3788122c`, `b1602d40`, `de526ce1`, `82f63ef5` y el commit final | Esta matriz, el paquete, el orden de habilitación y los dos verificadores |
| Resto | Ver la matriz | Integrados en `develop` | — | Pruebas en `Backend/tests` |

E7-13, E7-10 y E0-08 están integradas. La rama de auditoría es la última.

## Avance real

**Método.** El avance es la suma de las horas planificadas en cada issue: BE+DB, FE y QA, 857 h en total. Una historia cuenta en una dimensión solo si cumple por completo esa dimensión. No se cuentan avances parciales. E7-18 queda fuera.

| Dimensión | Horas | % |
| --- | --- | --- |
| Backend y base de datos implementados y validados en local | 402 / 430 | 93,5 % (incluye 48 h de E7-14 y 28 h de E7-15) |
| Backend y base de datos en `develop` | 326 / 430 | 75,8 % (E7-14 y E7-15 locales, tres puntos interbancarios de E7-12 pendientes de integración) |
| Frontend completo | 178 / 306 | 58,2 % (sin E7-17: la pantalla no tiene testigo ni aprobación) |
| Implementación total, BE+FE | 504 / 736 | 68,5 % |
| Issues cerrados (#401, #51, #61, #404, #53, #408) | 341 / 857 | 39,8 % |
| Migración en Azure | 20 / 20 controles | 100 %, incluida E0-08 |
| Disponibilidad operativa (habilitada en Azure) | Banderas apagadas | 0 % |
| Certificación funcional (QA) | Sin evidencia | 0 % |

### Estado de cierre

En backend y base de datos quedan por implementar el flujo judicial E7-16 y los tres criterios de arqueo con testigo de E7-17. Son 28 h de la estimación original, sin incluir integración ni certificación. E7-12 conserva sus criterios integrados y su dependencia interbancaria está resuelta en el worktree local. E7-14 y E7-15 quedan pendientes de integración, despliegue, configuración institucional y certificación. El conteo de despliegue de ventanilla en la tabla corresponde a su corte histórico y excluye el paquete interbancario. [Revisión previa a commits](E7-interbancarias-revision-final.md).

- **Ya cerradas:** E7-01, E7-02, E7-04, E7-07, E7-09, E7-12.
- **Pueden cerrarse cuando haya migración, habilitación y QA en el ambiente:** E7-03, E7-06, E7-11. El backend de estas historias está completo.
- **Siguen abiertas por configuración y habilitación:**
  - E7-08: permisos y bandera del reverso.
  - E7-10: códigos de procesamiento, `Permitido=1` y banderas.
- **Pueden cerrarse tras QA en el ambiente:** E7-13, integrada y desplegada.
- **Siguen abiertas por Contabilidad:**
  - E7-05: solo el impuesto.
  - E7-17: ARQUEO; además, antes necesita la corrección de backend (ver la matriz).
  - E7-14 tiene implementación local con tarifa cero. E7-15 tiene el circuito de recepción y resolución local con conciliación, pendiente de certificación institucional. E7-16 sigue pendiente de implementación.

Ninguna historia se declara terminada mientras dependa de configuración, integración, aprobación institucional o certificación.

## Orden de integración

1. ~~`fix/e7-13-boveda-sin-efectivo`~~: integrada (#713, squash `37c4d217`).
2. ~~`feat/e7-10-aporte-ventanilla`~~: integrada (#715, merge `8ab4c49a`).
3. ~~`fix/e0-08-rechazo-definitivo-diferido`~~: integrada (#717, merge `5a7a970a`).
4. `audit/e7-cierre`: solo documentación y verificadores de solo lectura.

## Pasos para completar la habilitación

El estado desplegado de ventanilla corresponde al corte de la matriz. El circuito interbancario y su integración con el fin de día están en la rama local. Consulta el [orden de habilitación de ventanilla](E7-orden-habilitacion-ventanilla.md) y el [paquete de migraciones interbancarias](../scripts/sql/e7/interbancarias_ssms/LEEME.md).
