# E7-07 · Comprobante de ventanilla

`GET /api/v1/transacciones/{idTransaccion}/comprobante` entrega un PDF descargable con
`Cache-Control: no-store`. Cubre depósitos, retiros y transferencias enviadas. Requiere
`trx-comprobante` en WorkOS y que la operación sea de una jornada propia en la agencia operativa;
las ajenas responden 404. El PDF se genera a pedido y no se guarda.

## Contenido

- Las cuentas, incluida la de destino, muestran solo los últimos cuatro dígitos.
- "En ventanilla" es el nombre registrado en la operación (`Transacciones.TransaccionPersona`).
- En una transferencia, la comisión es la que paga el origen.
- Si la comisión tiene impuesto (E7-05), se imprime aparte y "Comisión" queda sin él.

El **saldo posterior** se imprime solo si se cumplen las tres condiciones:

1. La persona en ventanilla fue el titular o un autorizado.
2. El cajero revisó su documento y coincide con el registrado. En un depósito, `depositante` admite
   `tipoDocumento` y `numeroDocumento` para el titular (opcionales) y para el rol `Autorizado`
   (obligatorios). Sin documento, `rol: Titular` es solo una declaración y no revela el saldo.
3. Es la primera impresión. La copia puede recibirla otra persona.

El valor es el saldo que dejó la operación con sus comisiones, no el saldo actual.

## Registro de impresiones

Cada descarga agrega una fila a `Transacciones.ComprobanteImpresion` y un evento de auditoría en la
misma transacción; si la auditoría falla, la descarga también. Desde la segunda, el PDF dice
REIMPRESIÓN, con quién la generó y cuándo.

## Migraciones

| Base | Migración | Contenido |
| --- | --- | --- |
| CooperativaDB | `202611301900_comprobante_impresion` | Tabla de impresiones. Sin ella el endpoint no funciona |
| SeguridadDB | `202612081500_e707_eventos_comprobante` | Módulo y severidad de los dos eventos |

## Pendiente

El comprobante del reverso depende de E7-08.

## Pruebas SQL locales

```powershell
$env:E7_COMPROBANTES_SQL = "1"
python -m pytest tests/integration/test_comprobantes_sql_local.py -p no:cacheprovider
```
