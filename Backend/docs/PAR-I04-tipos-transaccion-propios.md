# PAR-I04 · Tipos de transacción propios de cada cooperativa

Una cooperativa puede crear sus tipos de transacción ("Depósito de remesas", "Retiro de
ayuda social") desde la configuración, sin desplegar. Cada tipo propio **nace de
`Deposito` o de `Retiro`** y hereda de él todo lo que mueve dinero.

| Lo define la cooperativa | Se hereda del tipo base |
|---|---|
| Código, nombre y estado | Naturaleza y efecto en el saldo |
| Canales en los que se usa (hoy, ventanilla) | Autorización, límites, comisiones y horario del canal |
| Subproductos que admite (ninguno marcado = todos) | Plantilla y cuentas del asiento contable |
| | Numeración, comprobante, reverso y efectivo de caja |

El catálogo común (`Transacciones.TipoTransaccion` y `TipoTransaccionCanal`) no cambia.
La transacción se registra con el tipo base, y `TransaccionTipoEntidad` anota con qué tipo
propio se hizo y el nombre que tenía ese día: renombrarlo no altera lo ya impreso.

## Contabilidad

El asiento usa la plantilla del tipo base (`CAJA_DEPOSITO`, `RET_EFECTIVO_CAJA`) y la cuenta
de capital del subproducto de la cuenta. Un tipo propio no puede elegir cuentas contables.
`tests/integration/test_par_i04_tipos_propios_sql.py` lo comprueba en SQL Server: el
depósito y el retiro con tipo propio dejan las mismas cuentas, lados y montos que los
normales; el reverso los invierte; y el saldo del socio coincide con el contable.

## API

- `GET | POST /api/v1/catalogos/tipos-transaccion-propios` y `PUT …/{codigo}`. Edita ADMIN;
  ASESOR y SUPERVISOR consultan. El `GET` trae `canalesDisponibles`: los canales que
  admiten tipos propios y con qué tipos base. El tipo base no se edita. `PUT` exige la
  `version` leída. Cada cambio queda auditado con el valor anterior y el nuevo.
- `GET /api/v1/caja/cuentas/{idCuenta}/tipos-propios`: los tipos activos que admite esa
  cuenta en ventanilla (CAJERO).
- Depósito, retiro y prevalidación reciben `codigoTipoPropio`, opcional. Sin él, nada
  cambia. Aportes, transferencias y pago de redenciones no lo admiten.
- `nombreTipoPropio` aparece en el resultado de caja, el listado y el detalle de
  transacciones, y en «Operación» del comprobante y de su reverso.

| Código | Estado | Cuándo |
|---|---|---|
| `TIPO_PROPIO_NO_DISPONIBLE` | 422 | No existe, está inactivo o nace de otro tipo base |
| `TIPO_PROPIO_NO_PERMITIDO_EN_CANAL` | 422 | No está habilitado en el canal |
| `TIPO_PROPIO_NO_ADMITE_PRODUCTO` | 422 | No admite el subproducto de la cuenta |
| `CANAL_NO_ADMITE_TIPO_PROPIO` | 422 | Al configurar: el canal no ejecuta ese tipo |
| `SUBPRODUCTO_NO_DISPONIBLE` | 422 | Al configurar: el subproducto no está activo |
| `TIPO_PROPIO_DUPLICADO` | 409 | Ya hay uno con ese código o nombre |
| `VERSION_DESACTUALIZADA` | 409 | Otra persona lo editó antes |

## Despliegue

Aplicar `202701020900_par_i04_tipos_propios` en CooperativaDB **antes** de desplegar: el
comprobante y el listado de transacciones leen la tabla nueva. No siembra datos. Su reversa
se niega si alguna cooperativa ya registró tipos.

## Pendiente

El estado de cuenta y los reportes de caja siguen mostrando el tipo base.
