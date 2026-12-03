# E4-09 (#506) · Seguro de Depósitos

Contribución mensual al Seguro de Depósitos (prima fija y prima variable) y depósitos no
cubiertos. Esta entrega trae las piezas 1 a 4: la precondición del cierre mensual, los
parámetros, el evento de auditoría y la consulta del cálculo del mes. Los asientos
(pieza 5) quedan pendientes; ver [Pieza 5](#pieza-5-asientos-pendiente).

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

## Cálculo

Todo se calcula **al final del último día contable del mes** (`fechaCorte`).

- **Depósitos sujetos al seguro:** cuentas de los tipos de producto que tienen la clase
  contable `DEPOSITO_NO_CUBIERTO` (hoy los tipos 1, 2 y 6).
- **Saldo al corte:** el saldo actual menos el efecto de los movimientos con fecha
  contable posterior al corte. Solo cuentan saldos positivos.
- **Base:** la suma de esos saldos.
- **Prima fija y variable:** `base × tasa anual / 100 / 12`, redondeada al centavo
  (`ROUND_HALF_UP`).
- **No cubiertos:** por titular (`IdCliente`), la suma de sus depósitos menos la cobertura,
  si es positiva.
- **Ajuste:** total no cubierto menos el saldo contable de las cuentas de no cubiertos
  antes del mes. Positivo aumenta, negativo disminuye.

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
(después de las cuatro de E4-07). Revisa la cuenta que acredita la plantilla vigente
`CON_PRIMA_SEGURO_DEPOSITOS` (hoy 25059015):

- suma los créditos con fecha anterior al mes;
- resta los débitos (pagos) hasta el fin del mes.

| Resultado | Cuándo |
|---|---|
| `OK` | Lo pendiente es cero o negativo. |
| `FALLIDO` | Queda contribución de meses anteriores sin pagar. |
| `NO_DISPONIBLE` | No hay plantilla vigente de la prima. No bloquea el cierre. |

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

## Pieza 5: asientos (pendiente)

Un paso del cierre diario del **último día contable del mes** registrará los asientos, con
la fecha de ese día. No puede correr al aprobar el cierre mensual: para entonces todos los
días están cerrados y el trigger rechaza asientos en días cerrados (56110).

El registro de pasos actual de `cierre_diario` sirve, con estos ajustes:

1. **Escritura separada de la verificación.** `ejecutar_pasos` también corre en
   `GET /cierres-diarios/pendiente`, que confirma su transacción. El paso necesita una
   parte que escriba (`aplicar`) y que solo corra en `cerrar`.
2. **Orden.** Si un paso falla, `cerrar` confirma la transacción con el bloqueo. La
   escritura debe correr después de que todos los pasos pasen y antes de
   `totales_del_dia`. Así los asientos nuevos entran en los totales del día.
3. **Último día contable.** El paso comprueba que el día cerrado es el último día contable
   del mes. Los demás días no hace nada.
4. **Vista previa.** En el `GET`, la falta de parámetros sale como `FALLIDO`, así el día no
   se cierra sin ellos.
5. **Cuentas.** Las plantillas de no cubiertos (31 y 32) usan roles `PRODUCTO` por
   subproducto. El asiento puede tener que partirse por subproducto.
6. **Auditoría.** El evento se escribe dentro de la transacción del cierre.

## Decisiones para confirmar con el contador

- Las tasas son porcentajes anuales y el mes usa la doceava parte. Hay que confirmarlo
  contra la resolución vigente.
- La base son los saldos al cierre del último día contable, no un promedio.
- La cobertura se aplica por titular (`IdCliente`). Las cuentas conjuntas no se reparten.
