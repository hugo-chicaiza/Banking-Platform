# PAR-I05 · Reverso con fecha valor

Un reverso de ventanilla puede llevar una **fecha valor**: el día desde el que la operación
deja de contar para el interés de la cuenta. El reverso se contabiliza siempre en la fecha
contable vigente; los días ya cerrados no se tocan.

Aplica a los reversos de depósitos, retiros, aportes y transferencias de ventanilla. Sin
`fechaValor` todo sigue igual que antes.

## Qué se recalcula

Por cada día ya devengado, desde la fecha valor hasta el último procesado:

1. Saldo corregido: el saldo de ese día sin la operación ni sus comisiones.
2. Interés corregido: ese saldo con la tasa y la base de días **de ese día**.
3. La diferencia con lo devengado (y con los ajustes de reversos anteriores).

La suma queda en `Cuentas.InteresAjuste`, con el detalle por día en `InteresAjusteDia`.
`InteresDevengado` no cambia. Si la diferencia llega a un centavo, se contabiliza con la
plantilla `CUENTAS_INTERES_DEVENGO`: normal si el interés sube, con los lados contrarios si
baja. Los días aún sin devengar no necesitan ajuste: el devengo lee el saldo corregido.

**Ejemplo** (3,6 % anual, base 360: 100 USD ganan 0,01 al día). Con 300 USD devengados cinco
días hay 0,15. Se reversa un depósito de 100 con fecha valor del primer día: el interés
queda en 0,10 y el asiento debita 0,05 a intereses por pagar y los acredita al gasto.

## API

- `POST /api/v1/transacciones/{idTransaccion}/reverso` recibe `fechaValor`, opcional. Una
  persona lo pide y otra lo aprueba, como siempre; quien aprueba ve la fecha valor y el
  ajuste. Reverso, ajuste y asientos se guardan juntos o no se guarda nada.
- `GET /api/v1/transacciones/{idTransaccion}/reverso/vista-previa?fechaValor=` (CAJERO,
  SUPERVISOR): saldo actual y resultante, ajuste de interés por día y asientos. No escribe.
- El detalle de la transacción trae `fechaValor` en el reverso y en la operación original.

| Código | Estado | Cuándo |
|---|---|---|
| `FECHA_VALOR_INVALIDA` | 422 | Es anterior a la operación o posterior a la fecha contable vigente |
| `PERIODO_CONTABLE_NO_ABIERTO` | 409 | El mes de la fecha valor está cerrado |
| `INTERES_YA_PAGADO` | 409 | El interés de esos días ya se pagó a la cuenta |
| `SALDO_HISTORICO_INSUFICIENTE` | 409 | Algún día la cuenta habría quedado en negativo |
| `INTERES_CAMBIO_PRODUCTO` | 409 | La cuenta cambió de subproducto en esas fechas |
| `SOLICITUD_DESACTUALIZADA` | 409 | El ajuste cambió entre la solicitud y la aprobación (por ejemplo, se devengó otro día): se pide de nuevo |

## Despliegue

Aplicar `202701021000_par_i05_fecha_valor` en CooperativaDB **antes** de desplegar: el
devengo y el detalle de transacciones leen las tablas nuevas. No siembra datos. Su reversa
se niega si alguna cooperativa ya registró un reverso con fecha valor.

Mientras `E613_INICIO_DEVENGO` no tenga valor no hay días devengados y el ajuste es cero.

## Pendiente

- Pagos de cuotas de crédito: su reverso no admite `fechaValor` (400); falta recalcular mora
  e interés del crédito (#876).
- Cajero automático y redenciones se reversan por su propio flujo.

`tests/integration/test_par_i05_fecha_valor_sql.py` comprueba los importes en SQL Server.
