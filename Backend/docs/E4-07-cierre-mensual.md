# E4-07 (#385) · Cierre mensual con aprobación

Cierra un mes contable solo cuando todos sus días contables están cerrados (E4-06) y no
quedan asientos sin contabilizar. El cierre lo pide una persona y lo aprueba otra en E0-08
(`CON-CIERRE-MENSUAL`). Corrige lo que encontró QA en E6: el procedimiento anterior cerraba
un mes sin cierres diarios y no había flujo de solicitud y aprobación.

## Rutas

Las dos rutas están en `/api/v1/contabilidad`.

- **Roles:** CONTADOR, ADMIN y SUPERVISOR.
- **Matriz:** como todo el módulo, exigen la agencia matriz (`exigir_matriz`).
- **Vínculo:** el `POST` exige además el vínculo institucional (`exigir_id_interno`).
- **Catálogo:** las funciones son `contabilidad.cierreMensual.consultar` y `contabilidad.cierreMensual.solicitar`, en la sección `contabilidad.fecha`.

| Ruta | Éxito | Qué hace |
|---|---|---|
| `GET /periodos/{anio}/{mes}/cierre` | 200 `CierreMensual` | Estado del mes, resultado de cada precondición y la solicitud en curso, sin escribir. `puedeSolicitar` es falso si el mes está cerrado, falló alguna precondición o ya hay solicitud. |
| `POST /periodos/{anio}/{mes}/cierre` | 202 `SolicitudAceptada` | Valida y crea la solicitud `CON-CIERRE-MENSUAL`. El mes se cierra al aprobarse. |

Errores del `POST`:

| Status | Código | Cuándo |
|---|---|---|
| 404 | `PERIODO_NO_ENCONTRADO` | El mes no está en `Contabilidad.PeriodoContable`. |
| 409 | `PERIODO_YA_CERRADO` | El mes ya está cerrado. |
| 409 | `PERIODO_ANTERIOR_ABIERTO` | Un mes anterior sigue abierto. Si además falla otra precondición, este código manda; `bloqueos` trae todas. |
| 409 | `PERIODO_CON_PENDIENTES` | Falló alguna precondición. `bloqueos` trae una línea `CODIGO: detalle` por paso. |
| 409 | `SOLICITUD_YA_PENDIENTE` | Ya hay una solicitud en curso para el mes (E0-08). |

Si una precondición falla, no se crea nada y se audita `CON_CIERRE_MENSUAL_BLOQUEADO`.

## Precondiciones

Están en `cierre_mensual.PASOS`, en este orden. Se corren todas, para informar la lista
completa.

| Código | Falla si |
|---|---|
| `MESES_ANTERIORES` | Hay un mes anterior ABIERTO. No cuentan los meses anteriores al sistema (ver abajo). |
| `DIAS_SIN_CERRAR` | Un día contable del mes no tiene fila `CERRADO` en `Contabilidad.CierreDiario`, o el calendario no tiene días contables en el mes. |
| `ASIENTOS_SIN_CONTABILIZAR` | Hay asientos del mes en `BORRADOR` o `PENDIENTE_APROBACION`. |
| `ASIENTOS_DESCUADRADOS` | Un asiento `CONTABILIZADO` del mes no cuadra con sus líneas. |

**Ampliar:** `cierre_mensual.registrar_paso(PasoMes(...))` agrega un paso al final, por
ejemplo los pasos mensuales de cartera de E9-14 o lo que necesite E6-05.

**Meses anteriores al sistema:** son los que tienen días contables antes del primer día
cerrado en `CierreDiario`. Por la regla de días, nunca se podrán cerrar, así que no
bloquean a los siguientes. Mientras no haya ningún día cerrado, todos los meses con días
contables cuentan como anteriores al sistema.

## Aprobación y cierre

- **Operación:** `CON-CIERRE-MENSUAL` en `Seguridad.TransaccionesInterfaz`.
  - Objetivo `PeriodoContable` con id `AAAA-MM`, sin agencia.
  - Aprueba quien tenga `con-plantilla-aprobar`, el mismo permiso de los asientos manuales.
  - Quien la pidió no la aprueba: 403 `APROBADOR_ES_SOLICITANTE`.
- **Al aprobarse,** `cierre_mensual.cerrar` corre dentro de la transacción de E0-08:
  1. Toma el applock de contabilización (`bloquear_contabilizacion`). Así espera al motor, a bóveda, al cierre diario y a las aprobaciones de asientos, y los detiene hasta el commit.
  2. Bloquea la fila del período y vuelve a correr las precondiciones, porque el mes pudo cambiar desde la solicitud.
  3. Llama a `usp_CerrarPeriodo`. `CerradoPor` es el id interno del aprobador.
- **Si algo falla,** E0-08 revierte y la solicitud queda `Fallida`. El mes sigue ABIERTO y se puede pedir otra vez.
- **Un mes cerrado no se reabre nunca** (trigger, 56001).

## En la base

`usp_CerrarPeriodo` vuelve a verificar todo, así que ninguna ruta que lo llame se salta las
reglas. El trigger del período repite la regla de días para cualquier `UPDATE` directo.

| Número | Dónde | Código del contrato |
|---|---|---|
| 51501 | procedimiento | `PERIODO_NO_ENCONTRADO` |
| 51502, 56001 | procedimiento, trigger | `PERIODO_YA_CERRADO` |
| 51503 | procedimiento | `PERIODO_ANTERIOR_ABIERTO` |
| 51505, 56013 | procedimiento, trigger | `PERIODO_CON_PENDIENTES` (`DIAS_SIN_CERRAR`) |
| 51506, 56002 | procedimiento, trigger | `PERIODO_CON_PENDIENTES` (`ASIENTOS_SIN_CONTABILIZAR`) |
| 51504 | procedimiento | `PERIODO_CON_PENDIENTES` (`ASIENTOS_DESCUADRADOS`) |

Las definiciones viven también en `tests/sql/e407_*.sql`. La prueba
`test_cierre_mensual_exige_cierres_diarios` (workflow `e6-concurrencia-sql`) las corre en
SQL Server. Una prueba unitaria exige que sean iguales a lo que crea la migración.

## Auditoría

| Evento | Cuándo | Transacción |
|---|---|---|
| `CON_CIERRE_MENSUAL_SOLICITADO` | Al crear la solicitud (éxito o fallo). | No |
| `CON_CIERRE_MENSUAL_BLOQUEADO` | Una precondición falló al pedir; best-effort. | No |
| `CON_CIERRE_MENSUAL` | Lo escribe E0-08 al cerrar el mes. | Sí |

## Migraciones

En este orden:

1. **`cooperativa/202612031200_contabilidad_cierre_mensual`:** `CREATE OR ALTER` de `usp_CerrarPeriodo` y `trg_PeriodoContable_Cierre`. El `.down.sql` deja la versión anterior de ambos.
2. **`seguridad/202612031210_contabilidad_cierre_mensual`:** la operación `CON-CIERRE-MENSUAL` y los tres eventos. El `.down.sql` se detiene si ya hay solicitudes o registros en la bitácora.

Las dos exigen `SESSION_CONTEXT(N'migration_database')` igual a la base destino.

## Pendiente

- **Puesta en marcha:** el primer mes después de empezar con los cierres diarios solo se puede cerrar si el primer día cerrado fue su primer día contable. Si se empieza a mitad de mes, ese mes no se cierra por esta vía. Hay que definir con contabilidad cómo se trata (por ejemplo, empezar el día 1 o un cierre de apertura).
- **Front:** pantalla en `/contabilidad/fecha-contable` con el `GET` y el botón de solicitar.
- **E9-14:** registrar los pasos mensuales de cartera con `registrar_paso`.
