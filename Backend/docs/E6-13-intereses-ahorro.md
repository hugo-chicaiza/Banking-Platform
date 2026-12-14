# E6-13 · Intereses de ahorro

El cierre diario registra un día de devengo por fecha económica desde
`E613_INICIO_DEVENGO`. Incluye fines de semana y feriados. Si esos días no
tienen cierre, los procesa en orden en el cierre contable siguiente. Los
asientos llevan la fecha contable abierta que los ejecuta y el detalle
conserva la fecha económica original. La fecha inicial queda fijada al
procesar el primer día. Antes de habilitarla, Contabilidad debe conciliar los
saldos, auxiliares y posibles intereses anteriores al corte de entrada.

El devengo incluye saldo retenido. Usa la condición vigente del subproducto
en la fecha del cálculo. Conserva el acumulado a seis decimales por cuenta
y auxiliar y registra en contabilidad la diferencia entre el acumulado
anterior y el nuevo redondeados a centavos. Así queda un residuo para el
siguiente período y se concilia el pasivo con las capitalizaciones.

## Habilitación y verificación

1. Aplicar `202612141600_e613_intereses.up.sql` en CooperativaDB y comprobar
   el canal SIS, los tipos, las asignaciones contables vigentes y el
   parámetro existente después de aplicar la migración.
2. Contabilidad aprueba las plantillas para cada fecha operativa. El devengo
   carga `INTERES_GASTO` y abona `INTERES_POR_PAGAR` por `INTERES`.
   La capitalización sin retención admite la plantilla de E4-03 con
   `INTERES` en ambos lados. Una configuración con retención usa `INTERES`
   para el pasivo, `NETO` para `CAPITAL` y `RETENCION` para el auxiliar
   fiscal `250405`. Se comprueban las líneas contra el movimiento antes del
   commit. La tasa inicial de `CTA_INTERES_RETENCION_PORCENTAJE` es cero.
3. Configurar la fecha inicial en un entorno aislado y probar saldo de 1.000
   al 1,5 %, tasa cero, cambio de tasa, fin de período, repetición de un
   cierre y fallo de contabilización. Comparar los auxiliares con los
   importes registrados por cuenta.

El ensayo `tests/integration/test_e613_intereses_localdb.py` se ejecuta con
`E613_LOCALDB=1` en SQL Server LocalDB. Crea su propia base sintética,
aplica dos veces la migración y comprueba los saldos históricos, la
repetición del devengo y el rollback del registro de capitalización.

El paso usa la autorización existente del cierre diario y el bloqueo
transaccional de contabilización. La lectura usa `cuentas.consultar`,
comprueba la agencia activa y responde con `Cache-Control: no-store`. El
detalle y la liquidación se vinculan a asientos y, cuando hay crédito en el
saldo, a la transacción SIS. El movimiento de interés queda fuera de la vista
de movimientos iniciados por el cliente.
