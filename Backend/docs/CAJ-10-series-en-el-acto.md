# CAJ-10 · Series de billetes en el mismo acto de todo ingreso de efectivo

**Alcance:** depósito (E7-03), aporte a certificados (E7-10) y cobro de crédito en efectivo, ya sea de cuota o por cancelación (E9-09). Antes, las series del depósito se registraban en un segundo paso que el cajero podía omitir, y las del aporte no se podían registrar.

**Política institucional** (indicada por el tutor): el registro obligatorio aplica a los billetes de $100.

- El código no fija ninguna denominación: decide `CAJ_SERIES_DENOMINACIONES`, por agencia y vigencia (E0-09). Para el piloto, `["100.00"]` en la agencia 001.
- El modelo de manual de prevención de lavado de activos de la SEPS (4.6.4) contempla $50 y $100. Ampliar a $50 solo requiere cambiar el parámetro.

## Reglas

1. **Política común.** Los tres ingresos pasan por `AdaptadorVentanilla`:
   - `_denominaciones_con_serie` calcula los billetes del desglose que exigen serie.
   - Sin valor vigente de la política no se exige ni se acepta ninguna serie. El comportamiento es el mismo de antes.
2. **Validación antes de confirmar.** En el envío, `validar_series_del_desglose` exige una serie distinta por cada billete exigido y ninguna pieza de otra denominación (409 `SERIES_EFECTIVO_NO_COINCIDEN`).
   - Se comprueba antes de escribir nada. No deja transacción, movimiento, asiento, inventario, series ni número de comprobante.
   - La prevalidación (`POST /caja/jornadas/{id}/operaciones/prevalidacion`) **no** exige las series: solo informa `denominacionesConSerie`.
     - Admite `tipo` `Deposito`, `Retiro` y `Aporte_Certificado`. El aporte usa su adaptador (`AdaptadorAporte`), su bandera (`FUNCION_CAJA_APORTE`) y sus dependencias, igual que el envío. En la prevalidación valida E6-09 con `validar_aporte`, sin auditar el rechazo por tope ni activar la cuenta.
     - El cobro de crédito en efectivo deposita en `idCuentaOrigen`: se prevalida con `tipo: "Deposito"` y esa cuenta.
     - La política se lee en cada consulta y en cada envío. El envío vuelve a validar: si cambió entre la prevalidación y el envío, responde 409 `SERIES_EFECTIVO_NO_COINCIDEN` sin efectos.
3. **Tope.** Hasta 1000 billetes por cada denominación que exige serie (422 `LIMITE_SERIES_SUPERADO`).
   - Como los demás códigos de `codigos_rechazo` del núcleo E7-01, se registra como operación `Rechazada` (05), con su número de comprobante, sin efectos de dinero.
4. **Registro atómico.** `AdaptadorVentanilla.registrar_efectivo` inserta el movimiento de caja con su desglose y, en la misma transacción, ejecuta `Boveda.usp_RegistrarSeriesBilletes` por cada pieza, con la auditoría `REGISTRAR_SERIES`.
   - Cualquier rechazo del procedimiento (`XACT_ABORT`) revierte todo: transacción, saldos, movimiento de caja e inventario, asiento, comprobante y series.
5. **Mayúsculas.** «AB12» y «ab12» son la misma serie, como en `Boveda.BilleteSerie` (intercalación CI).
   - `SeriesBilletesRequest` las rechaza en la entrada (400 `DATOS_INVALIDOS`).
   - Se guardan en mayúsculas (`normalizar_serie`).
6. **Idempotencia.** Las piezas forman parte de la huella de la petición, ordenadas por denominación y con las series normalizadas.
   - Un reintento con la misma `registroUnico` y las mismas series, en cualquier orden o en cualquier combinación de mayúsculas, devuelve la operación original (200 `Idempotent-Replay`) sin registrar nada más.
   - Con otras series responde 409 `REGISTRO_UNICO_REUTILIZADO`.
   - Sin piezas, la huella es la misma que antes del cambio.
7. **Recirculación.** La unicidad de `Boveda.BilleteSerie` es por operación (`UQ_BilleteSerie_Transaccion_Serie`).
   - Un billete que ya entró en otra operación, reversada o no, puede volver a registrarse en una operación posterior. Solo se rechaza la repetición dentro de la misma operación.
8. **Aprobación monetaria (E7-06).** Las piezas viajan en la solicitud congelada. Las series se registran al aplicarse la operación aprobada, en su transacción.
   - Al aprobar se revalida contra la política **vigente en ese momento**. Si cambió mientras la solicitud estaba pendiente (se activó y faltan series, o se retiró y trae series), la aplicación responde 409 `SERIES_EFECTIVO_NO_COINCIDEN`, la solicitud queda `Fallida` con ese código y no hay ningún efecto. El cajero debe pedir una nueva operación con otra `registroUnico`.
   - Un reintento de una operación ya ejecutada (directa o aprobada) devuelve el resultado original aunque la política haya cambiado después: la repetición idempotente no vuelve a validar ni a registrar.
9. **Registro posterior (`POST /caja/depositos/{id}/series`).** Se conserva para operaciones antiguas, pero no permite eludir ni duplicar lo registrado en el acto:
   - una serie ya registrada en esa operación → 422 `SERIE_YA_REGISTRADA`;
   - más series que billetes del desglose → 422 `SERIES_SUPERAN_DESGLOSE`;
   - una denominación que la política no exige → 422 `DENOMINACION_SIN_SERIE`.
10. **Comprobante.** Con `denominacionesConSerie`, el comprobante del depósito o aporte trae `seriesRegistradas` (`[{idDenominacion, cantidad}]`) y `seriesPendientes` (denominaciones sin series; vacía en toda operación registrada en el acto). Si `seriesPendientes` no viene y sí `denominacionesConSerie`, es un comprobante anterior a este cambio: sus series se registran con el registro posterior.
11. **Crédito (E9-09).** El cobro entrega las piezas al depósito de Caja y ya no valida ni registra series por su cuenta. Su código de error y su huella no cambian.
   - La respuesta incluye `excedenteLimiteEfectivo` (P1), igual que el comprobante del depósito.

## Errores del procedimiento con código explícito

Antes salían como `DB_5120x`. Mismo estado HTTP (422).

| SQL | Código |
| --- | --- |
| 51204 | `SERIES_NO_ADMITIDAS_EN_OPERACION` |
| 51207 | `SERIE_INVALIDA` |
| 51208 | `SERIES_REPETIDAS` |
| 51209 | `SERIES_NO_COINCIDEN_CON_CANTIDAD` |
| 51210 | `SERIES_SUPERAN_MONTO` |
| 51211 | `SERIE_YA_REGISTRADA` |

## Aportes: migración `202612141900_caj10_series_ingresos` (propuesta)

El procedimiento está en el esquema `Boveda`; el cambio es mínimo y se hace desde Caja sin alterar ninguna otra regla de Bóveda.

- `usp_RegistrarSeriesBilletes` (versión CAJ-10 `202612091800`, huella `F8E9BDF2…`) solo acepta `Deposito` (51204).
- La migración cambia únicamente esa condición: acepta `Deposito` y `Aporte_Certificado`. Huella resultante: `81F3BA72…`.
- La firma, la tabla y las demás reglas no cambian.
- Solo reemplaza la versión `202612091800`: si ya está aplicada no hace nada, y ante cualquier otra versión se detiene (57712). Comprueba la huella instalada (57707). `.down.sql` restaura exactamente `F8E9BDF2…`, la versión del repositorio.
- **Importación BACPAC.** La base de Azure se importó por BACPAC, que vuelve a escribir los módulos sin el salto de línea final después de `END;`. El resto del texto queda idéntico byte a byte, así que cada versión tiene una segunda huella equivalente, y la migración admite las dos:

  | Versión | Tal como se crea | Importada por BACPAC |
  | --- | --- | --- |
  | `202612091800` | `F8E9BDF2…` | `401CFD69…` |
  | `202612141900` | `81F3BA72…` | `20E0E36E…` |

  Cualquier otra definición, incluida una con un cambio real en el cuerpo, sigue deteniéndose con 57712.

Mientras no se aplique:

- un aporte con billetes que exigen serie se rechaza entero, con 422 `SERIES_NO_ADMITIDAS_EN_OPERACION`, sin efectos;
- no se desactiva ningún control;
- los aportes sin esos billetes funcionan igual que antes.

Orden en Azure, lo aplica la persona responsable en SSMS:

1. Verificar que la huella instalada sea `F8E9BDF2…` o `401CFD69…` (la aplicada el 2026-12-09, importada por BACPAC).
2. Aplicar `.up.sql` con `migration_database`.
3. Verificar `81F3BA72…`: la migración crea la definición del repositorio, con su salto de línea final.

## Reverso y ciclo de vida de las series

**Hoy:**

- El reverso (E7-08 y el de `Pago_Credito`) no modifica `Boveda.BilleteSerie`. Las filas se conservan: no se pierde trazabilidad ni auditoría.
- El procedimiento no admite registrar series sobre una operación reversada o rechazada (51205).
- Probado: tras reversar un depósito, sus series siguen registradas y los mismos billetes pueden entrar en un depósito posterior.

**Alternativas** (requieren aprobación de Bóveda y Cumplimiento; no se implementan):

| Opción | Qué cambia | Ventaja | Costo |
| --- | --- | --- | --- |
| A. Sin cambios (actual) | Nada. La vigencia de una serie se deduce del estado de su transacción (`Transacciones.Transaccion.Estado`) | Sin migración. Trazabilidad completa | Los reportes deben unir con la transacción para excluir las reversadas |
| B. Estado en la serie | Nuevo valor de `CK_BilleteSerie_Estado` (p. ej. `REVERSADO`), que el reverso marca | La consulta de series es directa | Migración de una tabla de Bóveda. El reverso escribe en Bóveda |
| C. Evento separado | Tabla de eventos de serie (registro, reverso, verificación) | Historial completo por billete | Mayor alcance; diseño de Bóveda |

**Recomendación para el piloto:** A, sin cambios. B o C se deciden con Bóveda y Cumplimiento.

## Pruebas

- **Unitarias:** `tests/unit/test_caja_series_desglose.py` y `tests/unit/test_creditos_pagos_api.py`.
- **SQL Server local, copias desechables del laboratorio E7** (`E710_SQL_LOCAL=1`): `tests/integration/test_series_en_el_acto_sql_local.py`.
  - Política de 100, sin política y política de 10.
  - Prevalidación; rechazos sin efectos.
  - Prevalidación del aporte con la política vigente (sin, 100, 10, ambas), validaciones E6-09 sin auditar ni registrar, y comprobante con `seriesRegistradas` y `seriesPendientes`.
  - Tope; mayúsculas; idempotencia.
  - Concurrencia con la misma clave.
  - Rollback si el registro falla después del movimiento.
  - Aporte con y sin la migración, y su reversión.
  - Reverso y recirculación.
  - Cambio de la política con una aprobación monetaria pendiente, en ambos sentidos, y aprobación normal con sus series.
  - Reintentos (directos y aprobados) después de cambiar la política.
  - El registro posterior no añade ni repite series de una operación registrada en el acto.
- **Migración en SQL Server local** (copia desechable): `202612091800` → `up` (dos veces) → `down` (dos veces) → `up`; guardias 57710 (sin `migration_database`) y 57712 (versión de origen inesperada).
- **Cobro de crédito** (`E7_CAJ09_EXPORTACION_SQL=1`): `tests/integration/test_series_efectivo_compartidas_sql_local.py`.
