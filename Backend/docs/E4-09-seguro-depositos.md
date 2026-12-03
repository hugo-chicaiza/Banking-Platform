# E4-09 (#506) · Seguro de Depósitos

Contribución mensual al Seguro de Depósitos (prima fija y prima variable) y depósitos no
cubiertos. Trae la precondición del cierre mensual, los parámetros, el evento de
auditoría, la consulta del cálculo del mes y el paso del cierre diario que registra los
asientos el último día contable del mes.

## Ruta

`GET /api/v1/contabilidad/periodos/{anio}/{mes}/seguro-depositos` → 200 `SeguroDepositosMes`.

- **Roles:** CONTADOR, ADMIN y SUPERVISOR (los del cierre mensual), con agencia matriz.
- **Catálogo:** función `contabilidad.seguroDepositos.consultar`, en la sección `contabilidad.fecha`.
- **Escritura:** ninguna. Calcula el mes y muestra los asientos si ya se registraron.

| Status | Código | Cuándo |
|---|---|---|
| 400 | `DATOS_INVALIDOS` | Año fuera de 2000–2100 o mes fuera de 1–12. |
| 404 | `PERIODO_NO_ENCONTRADO` | El mes no está en `Contabilidad.PeriodoContable`. |
| 409 | `MES_SIN_DIAS_CONTABLES` | El calendario no tiene días contables en el mes. |
| 409 | `PARAMETRO_SIN_VALOR` | Falta el valor vigente de una tasa o de la cobertura (criterio 5). `bloqueos` trae las claves. |
| 409 | `NO_CUBIERTOS_SIN_CUENTA` | Un subproducto con depósitos no tiene las cuentas de no cubiertos, o una cuenta con saldo no tiene contrapartida. `bloqueos` dice cuál. |

## Cálculo

Todo se calcula **al final del último día contable del mes** (`fechaCorte`).

- **Depósitos sujetos al seguro:** cuentas de los tipos de producto que tienen la clase
  contable `DEPOSITO_NO_CUBIERTO`. Hoy son 1 (cuenta de ahorro), 2 (cuenta corriente) y
  6 (depósito a plazo). No entran los certificados de aportación (3), los créditos ni
  las tarjetas.
- **Saldo al corte:** el saldo actual menos el efecto de los movimientos con fecha
  contable posterior al corte. Solo cuentan saldos positivos.
- **Base:** la suma de esos saldos.
- **Prima fija y variable:** `base × tasa anual / 100 / 12`, redondeada al centavo
  (`ROUND_HALF_UP`).
- **No cubiertos:** por titular (`IdCliente`), la suma de sus depósitos menos la cobertura,
  si es positiva.
- **Por cuenta contable:** el exceso de cada titular se reparte entre sus cuentas en
  proporción a su saldo (los centavos del redondeo van a la de mayor saldo). Cada cuenta
  usa la pareja de cuentas contables de su subproducto (`DEPOSITO_NO_CUBIERTO` y
  `CONTRA_DEPOSITO_NO_CUBIERTO`), y se suma por pareja. Hoy todos los subproductos usan
  la misma pareja (740405 y 7304), así que sale un solo grupo.
- **Ajuste:** por pareja, el total menos el saldo contable de esa cuenta de no cubiertos
  antes del mes. Positivo aumenta, negativo disminuye. Una cuenta con saldo anterior y
  sin depósitos este mes baja a cero.

## Parámetros (E0-09, sin valor)

| Clave | Tipo | Unidad | Rango |
|---|---|---|---|
| `SEGURO_DEPOSITOS_PRIMA_FIJA` | Decimal | Porcentaje (anual) | 0–100 |
| `SEGURO_DEPOSITOS_PRIMA_VARIABLE` | Decimal | Porcentaje (anual) | 0–100 |
| `SEGURO_DEPOSITOS_COBERTURA` | Decimal | USD | ≥ 0 |

La Junta fija los valores y el contador los registra por E0-09, con vigencia. La migración
no les pone valor.

## Precondición del cierre mensual (criterio 4)

`CONTRIBUCION_NO_PAGADA` se agrega a `cierre_mensual.PASOS` al importar `seguro_depositos`
(después de las cuatro de E4-07). Revisa la cuenta que acredita la plantilla
`CON_PRIMA_SEGURO_DEPOSITOS` en cualquiera de sus versiones aprobadas, sin mirar la
vigencia (hoy 25059015). Así también se revisan los meses anteriores a la plantilla:

- suma los créditos con fecha anterior al mes (las primas de meses anteriores);
- resta los débitos (pagos) hasta el fin del mes.

La prima del propio mes, registrada en su último día contable, no cuenta: se paga el mes
siguiente. Es lo mismo que «saldo de 25059015 al fin del mes menos lo acreditado en el
mes». Ejemplo: noviembre acredita 100 el 30-11, se paga el 10-12 y diciembre acredita 110
el 31-12. Al cerrar diciembre queda 100 − 100 = 0 y pasa. Sin el pago del 10-12 quedan
100 pendientes y bloquea.

Solo cuenta lo que pasó por asientos. Un saldo inicial cargado en la cuenta sin asiento
no se ve.

| Resultado | Cuándo |
|---|---|
| `OK` | Lo pendiente es cero o negativo. |
| `FALLIDO` | Queda contribución de meses anteriores sin pagar. |
| `NO_DISPONIBLE` | La plantilla de la prima no existe o no está aprobada. No bloquea el cierre. |

Es una verificación solo de Python: `usp_CerrarPeriodo` no la repite.

## Migraciones

1. **`cooperativa/202612031300_contabilidad_seguro_depositos`:** los tres parámetros, sin
   valor. El `.down.sql` se detiene si alguno ya tiene valores.
2. **`seguridad/202612031310_contabilidad_seguro_depositos`:** el evento
   `CON_PRIMA_SEGURO_DEPOSITOS` (contabilidad, Sensible, `EnTransaccion = 1`). El `.down.sql`
   se detiene si ya hay registros en la bitácora.

No hay tabla de cálculo. Cada asiento del mes se registra una sola vez gracias a la clave
de evento del motor:

- `CON_PRIMA_SEGURO_DEPOSITOS:AAAA-MM`
- `CON_DEPOSITOS_NO_CUBIERTOS:AAAA-MM`

## Paso del cierre diario `SEGURO_DEPOSITOS`

Se registra en `cierre_diario.PASOS` (después de `CUADRE_DEL_DIA`) al importar
`seguro_depositos`. No puede correr al aprobar el cierre mensual: para entonces todos los
días están cerrados y el trigger rechaza asientos en días cerrados (56110).

- **Solo el último día contable del mes.** Los demás días responde OK sin leer nada más.
- **Vista previa (`GET /cierres-diarios/pendiente`) y verificación del cierre.** Calcula
  el mes y responde FALLIDO si faltan parámetros, cuentas de no cubiertos o plantillas
  vigentes. Así el día no se cierra sin ellos. Si todo está, dice qué va a registrar.
- **Escritura (`aplicar`).** Solo en `POST /cierres-diarios`, después de que todas las
  verificaciones pasan y antes de calcular los totales del día. Los asientos entran en
  los totales del cierre. Nunca corre en la vista previa.
- **Asientos,** con la fecha del día que se cierra, la agencia matriz y el usuario que
  cierra:
  - `CON_PRIMA_SEGURO_DEPOSITOS` (prima fija y variable), clave
    `CON_PRIMA_SEGURO_DEPOSITOS:AAAA-MM`, si la prima es mayor que cero;
  - uno por pareja de cuentas con ajuste, `CON_DEPOSITOS_NO_CUBIERTOS_ALTA` si sube o
    `_BAJA` si baja, clave `CON_DEPOSITOS_NO_CUBIERTOS:AAAA-MM:<cuenta>-<contra>`.
- **Auditoría.** El evento `CON_PRIMA_SEGURO_DEPOSITOS` se escribe en la bandeja dentro de
  la misma transacción, con los ids de los asientos.
- **Todo o nada.** Si un asiento falla (`SEGURO_DEPOSITOS_RECHAZADO`,
  `AGENCIA_MATRIZ_REQUERIDA`), el día no se cierra y no queda ningún asiento.

El registro de pasos de `cierre_diario` ganó un campo opcional `aplicar(conn, dia,
contexto)` (`ContextoCierre`: usuario, actor e ip) y la función `aplicar_pasos`.

**Consecuencia en dev:** mientras los tres parámetros no tengan valor, el último día
contable de cada mes no se puede cerrar (el paso sale FALLIDO).

## Decisiones para confirmar con el contador

- Las tasas son porcentajes anuales y el mes usa la doceava parte. Hay que confirmarlo
  contra la resolución vigente.
- La base son los saldos al cierre del último día contable, no un promedio.
- La cobertura se aplica por titular (`IdCliente`). Las cuentas conjuntas no se reparten.
