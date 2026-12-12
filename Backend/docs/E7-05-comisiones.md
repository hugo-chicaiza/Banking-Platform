# E7-05 · Comisiones y exoneración en ventanilla

Cada cobro registra `TRX_COMISION_COBRADA` y cada exoneración `TRX_COMISION_EXONERADA`, en la misma
transacción de la operación. La migración `202612081510_e705_eventos_comision` (SeguridadDB) les
asigna módulo y severidad. Se verifica con `scripts/sql/verificacion/e705_seguridad.sql`.

La regla de exoneración la resuelve E1-12 por especificidad; un empate responde
`409 EXONERACION_AMBIGUA`. `TransaccionComision.IdExoneracion` guarda la regla aplicada.

## Impuesto de la comisión (D-18)

El mecanismo está listo y **apagado**. Mientras `FUNCION_COMISION_IMPUESTO` sea `false`, ningún cobro
cambia. Encendido, una comisión que se cobra sin configuración completa responde
`503 IMPUESTO_COMISION_NO_CONFIGURADO`: la falta de datos nunca equivale a una exención.

### Dónde se configura

| Dato | Dónde | Vigencia y aprobación |
| --- | --- | --- |
| Tratamiento por comisión: `GRAVADA`, `EXENTA` o `NO_SUJETA` | `POST /api/v1/parametros/comisiones/{idComision}/impuestos` | Versiones; cola E0-08, `PAR-COMISION` |
| Si la tarifa ya incluye el impuesto (solo `GRAVADA`) | El mismo | Las mismas |
| Porcentaje | Parámetro `TRX_IMPUESTO_COMISION_PORCENTAJE` | E1-10 y E0-08 |
| Cuenta contable | Versión de la plantilla `CUENTAS_COMISION` con `IMPUESTO` al débito (`PRODUCTO`/`CAPITAL`) y al crédito | E4-03 |
| Activación | Parámetro `FUNCION_COMISION_IMPUESTO` | E1-10 y E0-08 |

No se usa `Credito.Impuesto`: guarda un solo valor por código, sin versiones, API ni aprobación, y lo
consume la originación de créditos (SOLCA).

### Cómo se calcula

1. E1-12 resuelve la tarifa y la exoneración, sin cambios.
2. Sobre lo que se cobra se aplica la regla vigente en la **fecha contable**. Una exoneración parcial
   grava solo lo cobrado; una total no genera impuesto.
3. El impuesto se redondea al centavo por comisión, con la mitad hacia arriba. Si la tarifa lo incluye,
   la base es `total / (1 + porcentaje)` y el total no cambia.
4. El total entra en el autorizador (fondos y saldo mínimo), en un único débito y en un único asiento,
   todo en la transacción de la operación.

Si la regla es distinta en la fecha real y en la contable (después del corte o en un día no hábil,
cerca de un cambio), responde `409 IMPUESTO_VIGENCIA_INCOMPATIBLE`. El contador debe confirmar cuál
rige; mientras tanto, esas comisiones no se cobran con una regla dudosa.

### Qué queda registrado

`TransaccionComision` guarda el tratamiento (`IdComisionImpuesto`), `BaseImponible`,
`PorcentajeImpuesto`, su origen (`IdParametroImpuesto`) y `MontoImpuesto`. `MontoAplicado` es el total
debitado. Por eso los reversos (E7-08) devuelven los importes originales aunque cambie el porcentaje:
reversan el cobro y su asiento, sin recalcular.

El comprobante (E7-07) imprime el impuesto aparte y el detalle (E7-12) lo muestra por comisión. El
campo `comision` de las respuestas de Caja es el total con impuesto.

### Alcance

Cubre toda comisión que cobra el núcleo de transacciones (E7-01): ventanilla, los dos lados de una
transferencia y el **retiro por ATM** (E10-01), que usa el mismo núcleo. No hay lógica propia por canal,
y el reverso de ATM devuelve el cobro original. Por eso, antes de activar, las comisiones de ATM también
necesitan tratamiento; si no, sus retiros con comisión responden 503.

### Aplicación

`202612081800_e705_impuesto_comision` (CooperativaDB), con
`scripts/sql/verificacion/e705_impuesto_comision.sql` antes y después. El código funciona sin ella.

### Pendiente de D-18

Solo confirmación institucional: tratamiento de cada comisión y si su tarifa incluye el impuesto,
porcentaje, cuenta contable y fecha de inicio. Incluye las comisiones de ATM.

Para activar, en orden: versión de la plantilla, porcentaje, tratamiento de **todas** las comisiones que
se cobran y, al final, la función. Entre el corte del día hábil anterior y el inicio, las operaciones con
comisión se rechazan (`IMPUESTO_VIGENCIA_INCOMPATIBLE`); afecta al ATM, que opera a toda hora. Conviene
empezar un día hábil que siga a otro hábil.

Scripts en `scripts/sql/e7/`: `verificar_e705_impuesto.sql` (solo lectura) y `configurar_e705_impuesto.sql`, con
los valores en blanco y en modo ensayo. Su `@Accion` carga los valores (`CARGAR`) o comprueba, sin escribir, que
no falte nada para encender la función (`COMPROBAR`). `CARGAR` es solo para la carga inicial aprobada por acta:
no pasa por la cola E0-08, deja el evento `PAR_VALOR_REGISTRADO` con el acta, quien registra y quien aprueba, y se
niega si el porcentaje tuvo algún valor (cancelados incluidos) o la comisión algún tratamiento. Los cambios
posteriores van por la API (`PAR-EDITAR`, `PAR-CANCELAR` o `PAR-COMISION`).

D10: `FUNCION_COMISION_IMPUESTO` es sensible. El script ya no la enciende ni la apaga (`ACTIVAR` y `APAGAR` se
rechazan); se cambia por la API de parámetros con aprobación `PAR-EDITAR` de otra persona.
