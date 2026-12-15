# E7-12 · Consulta de transacciones y fin de día de agencia

Solo lectura. No requiere migraciones ni configuración.

## Búsqueda: `GET /api/v1/transacciones`

Filtros nuevos: `idCajero` (quien registró la operación), `idJornadaCaja` y `numeroComprobante`
(coincidencia exacta). El rango `desde`/`hasta` sigue siendo obligatorio y el alcance por agencia
no cambia.

## Detalle: `GET /api/v1/transacciones/{idTransaccion}`

Agrega a los campos anteriores:

| Campo | Contenido |
| --- | --- |
| `movimientosCuenta`, `movimientosCaja` | Movimientos generados; no incluyen saldos |
| `comisiones` | Total cobrado con su impuesto (E7-05), o motivo de exoneración |
| `asientos` | Asientos enlazados a la transacción o a su movimiento de caja |
| `persona` | Persona en ventanilla; del documento solo se ven los últimos 4 caracteres |
| `aprobacion` | Solicitud E0-08 que autorizó la operación, si la hubo |
| `reverso` | Transacción que reversó a esta |
| `motivoReverso` | Solo si esta transacción es un reverso |
| `impresiones` | Emisiones del comprobante; `null` si falta la tabla de E7-07 |

`impresiones` será `null` en cada base donde no se haya aplicado
`202611301900_comprobante_impresion`.

## Fin de día: `GET /api/v1/caja/agencias/{idAgencia}/fin-de-dia`

Roles: `SUPERVISOR`, `CONTADOR` y `AUDITOR`, en sus agencias. `fecha` es opcional; por defecto, el
día contable vigente. Una fecha posterior responde 400 `FECHA_FUTURA`.

Cada punto es `OK`, `FALLIDO` o `NO_DISPONIBLE`. `listo` es verdadero si ninguno es `FALLIDO`, el
mismo criterio del cierre diario (E4-06). Esta consulta no cierra ni bloquea nada.

| Punto | Falla cuando |
| --- | --- |
| `JORNADAS_CERRADAS` | Hay jornadas abiertas del día o anteriores |
| `CONTEOS_AUTORIZADOS` | Falta el conteo o la autorización de una diferencia |
| `EFECTIVO_DEVUELTO` | Lo devuelto no es igual a lo contado, o hay una devolución sin resolver |
| `BOVEDA_CUADRADA` | El saldo no es igual a la suma de denominaciones |
| `SOLICITUDES_RESUELTAS` | Hay aprobaciones, dotaciones o movimientos de bóveda pendientes |
| `INTERBANCARIAS_ENVIADAS` | Órdenes de la agencia aprobadas y elegibles para el último corte vencido que todavía no se habían enviado al momento de observación. `NO_DISPONIBLE` antes del corte o sin configuración de E7-14. |
| `INTERBANCARIAS_CONCILIACION_SALIDA` | Obligaciones salientes abiertas al corte, importe y diferencia del cierre contable. Un movimiento ajeno o un auxiliar no válido impide certificar el corte. |
| `INTERBANCARIAS_CONCILIACION_TRANSITO` | Obligaciones de tránsito abiertas al corte y resultado del auxiliar del mismo día contable. `FALLIDO` si hay diferencias o evidencia no certificable. |

Si falta el cálculo nocturno o el día sigue abierto, los puntos de conciliación informan `NO_DISPONIBLE` y muestran las obligaciones que ya tienen efecto. Cada punto mantiene el contrato `PuntoFinDeDia`. La conciliación se consulta con el alcance por organización y agencia de E7-12. Las diferencias registradas se muestran en `detalle` y el estado `FALLIDO` afecta la evaluación `listo`.

- Una jornada abierta aparece también en los puntos de conteo y efectivo.
- `pendientes` muestra hasta 50 elementos con su enlace; `cantidad` es el total.
- El punto de bóveda usa el saldo actual aunque se consulte una fecha pasada, porque no se guarda
  un saldo por día.
- Si SeguridadDB no responde, la consulta falla: nunca informa un falso `OK`.

## Pruebas SQL locales

Leen `CooperativaDB_E7_Actual_Lab` y `SeguridadDB_E7_Actual_Lab`, sin modificarlas:

```powershell
$env:E712_SQL_LOCAL = "1"
python -m pytest tests/integration/test_e712_sql_local.py -p no:cacheprovider
```
