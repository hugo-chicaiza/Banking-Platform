# E9-08 / E9-09 · Desembolso y pago de crédito en el canal SIS

La migración `202612081400_e9_catalogo_sis` (CooperativaDB) agrega dos filas a
`Transacciones.TipoTransaccionCanal`. Ambas nacen deshabilitadas.

**Estado:** aplicada manualmente y verificada en Azure Dev el 2026-12-08. Ambas filas dan `OK` con
`Permitido = 0`. Una migración aplicada no se edita: cualquier corrección va en una nueva.

## Valores acordados

Propuestos por Transacciones y aprobados por el equipo de créditos el 2026-12-08.

| Campo | Desembolso (E9-08, #31) | Pago (E9-09, #34) |
| --- | --- | --- |
| `CodigoTipo` | `Desembolso_Credito` | `Pago_Credito` |
| `CodigoProcesamiento` | `280000` | `500000` |
| `PrefijoComprobante` | `DES` | `PCR` |
| `CodigoTipoAsiento` | `CREDITO_DESEMBOLSO_CUENTA` | `CREDITO_PAGO` |
| `CodigoMovimientoCaja` | `NULL` | `NULL` |
| `Permitido` | `0` | `0` |

`IdCanal` se obtiene por `CodigoCanal = 'SIS'`. El comprobante resultante tiene la forma
`DES-20261208-000001`. Los reversos usan el mismo código y prefijo que el original.

### `CodigoTipoAsiento` contiene el código de la plantilla

| Operación | Tipo de asiento (`TiposAsiento.Codigo`) | Plantilla (`CodigoPlantilla`) | Valor en la fila |
| --- | --- | --- | --- |
| Desembolso | `CREDITO_DESEMBOLSO` | `CREDITO_DESEMBOLSO_CUENTA` | la plantilla |
| Pago | `CREDITO_PAGO` | `CREDITO_PAGO` | coinciden |

A pesar del nombre de la columna, el productor SIS usa su valor como código de plantilla, y
`creditos/desembolso_sis.py` exige `CREDITO_DESEMBOLSO_CUENTA`. Con el tipo de asiento
`CREDITO_DESEMBOLSO`, el desembolso responde 409 `PLANTILLA_NO_DEFINIDA`. La redención de
aportes (`APORTE_REDENCION_AHORRO`) sigue el mismo criterio. La migración comprueba que cada
plantilla esté activa y pertenezca a su tipo de asiento.

## Aplicación en SSMS

Todo en **una misma ventana** conectada a CooperativaDB:

1. Ejecutar `scripts/sql/e9/verificar_catalogo_sis.sql` y guardar el resultado 3. El resultado 2
   debe decir `SIN APLICAR`.
2. `EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'CooperativaDB';`
3. Ejecutar `migrations/cooperativa/202612081400_e9_catalogo_sis.up.sql`.
4. Repetir el verificador: el resultado 2 debe decir `OK` en ambas filas y el 3 debe ser idéntico.

Cualquier incompatibilidad produce el error 57960 sin cambios. Se puede repetir: conserva las
filas compatibles y no modifica su `Permitido`.

El `down` retira las dos filas. Se niega si alguna está habilitada o cambió, o si ya hay
transacciones SIS de crédito, incluidas las rechazadas.

## Prerrequisitos para habilitar en QA

Estado leído en Azure Dev el 2026-12-08. El resultado 6 del verificador lo actualiza.

| # | Prerrequisito | Afecta | Estado | Si falta |
| --- | --- | --- | --- | --- |
| 1 | Confirmar las bandas de cartera (`Credito.Configuracion`, clase `bandas`) | Desembolso y pagos con capital | Pendiente: `PorConfirmar = 1` | 409 `BANDAS_NO_CONFIGURADAS` |
| 2 | Asociar SOLCA a los créditos que correspondan | Desembolso | Pendiente: sin asociaciones | Desembolsa **sin retener** el impuesto y sin error |
| 3 | Aprobar la plantilla `CREDITO_PAGO` | Pago | Pendiente: activa sin aprobador | El motor la usa igual; es un control contable |
| 4 | Cuenta de `SEGUROS` por subproducto (`Credito.CuentaPagoRubro`) | Pagos con seguro | Pendiente: tabla vacía | 409 `CUENTA_RUBRO_PAGO_NO_CONFIGURADA` |
| 5 | Cuenta de `IMPUESTOS` por subproducto | Pagos con impuesto en la cuota | Pendiente: tabla vacía | 409 `CUENTA_RUBRO_PAGO_NO_CONFIGURADA` |
| 6 | Confirmar condiciones (días de gracia) y recargos | Pagos con mora | Pendiente | La mora no se calcula |

El verificador comprueba si existe **alguna** configuración; `CUMPLE` no garantiza que cubra el
subproducto que se va a probar. También falta comprobar en QA los permisos efectivos en WorkOS y
SeguridadDB. Para reversar pagos hay que activar `FUNCION_TRANSACCION_REVERSO`, hoy en `false`;
esa función es general y habilita más que los pagos de crédito. El cobro en efectivo requiere su
propia configuración en VENT, fuera de este cambio.

## Habilitación

Cuando los prerrequisitos de una operación estén confirmados, su responsable cambia solo esa fila
a `Permitido = 1`. Conviene habilitar primero el desembolso: sin créditos no hay cuotas que pagar.

- Habilitada, la operación no aplica cupos de subproducto, cuenta ni institución (regla de SIS).
- Volver a `Permitido = 0` también **bloquea los reversos** de esa operación, porque leen la misma
  fila. Antes de deshabilitar, confirmar que no haya reversos pendientes; el del desembolso solo se
  admite en su día contable.

## Pruebas

`tests/integration/test_e9_catalogo_sis_sql_local.py`, en bases locales desechables:

```powershell
$env:E9_CATALOGO_SQL = "1"
python -m pytest tests/integration/test_e9_catalogo_sis_sql_local.py -p no:cacheprovider
```
