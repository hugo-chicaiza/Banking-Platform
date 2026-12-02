# E4-02 · Libro mayor (#453) y balance de comprobación (#454)

Los saldos se calculan desde los movimientos, no desde `CuentasContables.Saldo`. Por eso
se pueden obtener a cualquier fecha. Las dos rutas son de solo lectura y no necesitan
migración.

## Rutas (`/api/v1/contabilidad`)

- **Roles:** CONTADOR, AUDITOR, ADMIN y SUPERVISOR, igual que la lectura contable actual.
- **Matriz:** como todo el módulo, exigen la agencia matriz.
- **Alcance:** el de `agencia_consulta_asientos`, igual que CON-04. Con alcance parcial se
  consulta solo la agencia operativa: sin `idAgencia` se usa esa, y otra responde 403
  `AGENCIA_OPERATIVA_REQUERIDA`.

| Ruta | Parámetros | Respuesta |
|---|---|---|
| `GET /cuentas-contables/{idCuentaContable}/mayor` (CON08Mayor) | `fechaDesde` y `fechaHasta` (obligatorios, hasta 93 días), `idAgencia`, `page` y `pageSize` (hasta 100; por defecto 50) | `MayorCuenta` |
| `GET /balance-comprobacion` (CON09Balance) | `fechaDesde` y `fechaHasta` (obligatorios, hasta 366 días), `idAgencia` y `nivel` (1, 2, 4 o 6; por defecto 6) | `BalanceComprobacion` |

**`MayorCuenta`:**
- **Cabecera:** `idCuentaContable`, `codigoCuenta`, `nombreCuenta`, `naturaleza`, `esGrupo`,
  `fechaDesde`, `fechaHasta` e `idAgencia`.
- **Totales:** `saldoInicial`, `totalDebito`, `totalCredito` y `saldoFinal`.
- **Paginación:** `page`, `pageSize` y `total`.
- **`movimientos[]`:** `fechaAsiento`, `idAsientoContable`, `numeroAsiento`, `concepto`,
  `codigoCuenta`, `tipoMovimiento`, `monto`, `saldoAcumulado` e `idAgencia`.

**`BalanceComprobacion`:**
- **Cabecera:** `fechaDesde`, `fechaHasta`, `idAgencia` y `nivel`.
- **`cuentas[]`:** `idCuentaContable`, `codigoCuenta`, `nombreCuenta`, `naturaleza`,
  `nivel`, `saldoInicial`, `debitos`, `creditos` y `saldoFinal`.
- **`totales`:** `debitos`, `creditos`, `activo`, `pasivo`, `patrimonio`, `ingresos`,
  `gastos`, `resultado` y `cuadra`.

**Errores:**

| Código | Cuándo |
|---|---|
| 400 `RANGO_REQUERIDO` | Falta `fechaDesde` o `fechaHasta`. |
| 400 `RANGO_INVALIDO` | `fechaHasta` es anterior a `fechaDesde`. |
| 400 `RANGO_EXCEDIDO` | Más de 93 días en el mayor o de 366 en el balance. Es una constante: el parámetro `CON_RANGO_MAX_DIAS` de E4-02 todavía no existe. |
| 400 `NIVEL_INVALIDO` | El nivel no es 1, 2, 4 ni 6. |
| 404 `CUENTA_NO_ENCONTRADA` | La cuenta del mayor no existe. |
| 403 | `SIN_PERMISO`, `ACCESO_EXCLUSIVO_MATRIZ` o `AGENCIA_OPERATIVA_REQUERIDA`. |

## Cálculo

- **Movimientos que cuentan:** los de asientos `CONTABILIZADO` y `REVERSADO`. El reverso
  es otro asiento contabilizado con los montos invertidos, y los dos se compensan.
  `ANULADO`, `BORRADOR` y `PENDIENTE_APROBACION` no cuentan.
- **Fecha y agencia:** la fecha es la `FechaAsiento` del asiento y la agencia, la del
  movimiento.
- **Signo:** deudora = débitos − créditos; acreedora = créditos − débitos.
- **Saldo inicial:** todo lo anterior a `fechaDesde`.
- **Saldo final:** el saldo inicial más los movimientos del rango, con su signo.
- **Mayor de un grupo:** junta la cuenta y todas sus descendientes (CTE recursivo por
  `IdCuentaSuperior`), con el signo de la cuenta pedida.
- **Saldo acumulado de cada línea:** se calcula con una ventana
  (`SUM ... OVER (ORDER BY FechaAsiento, NumeroAsiento, IdMovimientoContable)`) **antes**
  de `OFFSET/FETCH`. Así, la página 2 continúa el saldo de la página 1, y la última línea
  del rango da el saldo final.
- **Balance:**
  - **Nivel de una cuenta:** `LEN(CodigoCuenta)`.
  - **Asignación:** cada movimiento va al ancestro más profundo cuyo código no pase del
    nivel pedido; si la cuenta ya es de ese nivel o menos, va a ella misma. Por eso la
    suma de débitos es igual a la de créditos en cualquier nivel.
- **Ecuación contable:** se calcula por elemento con débitos y créditos crudos, sin
  depender de la naturaleza registrada en cada cuenta.
  - Activo = D − C de las cuentas que empiezan con 1.
  - Pasivo, Patrimonio e Ingresos = C − D de las que empiezan con 2, 3 y 5.
  - Gastos = D − C de las que empiezan con 4.
  - Resultado = Ingresos − Gastos.
  - `cuadra` es verdadero si débitos = créditos y Activo = Pasivo + Patrimonio + Resultado.
  - Las cuentas contingentes y de orden (6 y 7) entran en las filas, pero no en la
    ecuación.

## Datos de dev a tener en cuenta

- **Movimientos en cuentas de grupo (#457):** hay 34 movimientos cargados en cuentas con
  hijas.
  - En el mayor de una hoja no aparecen.
  - En el mayor del grupo, sí.
  - En el balance de nivel 6, la cuenta de grupo aparece con su propia fila. El balance
    cuadra igual.
  - Corregir esos datos es tarea de #457.
- **"El saldo final a hoy es igual al saldo del plan"** (criterio 2 de #453): depende de
  que `CuentasContables.Saldo` venga solo de movimientos. No se cumple si hay saldos
  cargados sin asientos, o si una cuenta hija tiene una naturaleza distinta de la de su
  padre. En ese caso, `usp_E401_AplicarSaldos` suma al padre con el signo de la hija.
  Hay que comprobarlo en dev.

## Pendiente

- La exportación CSV y PDF (#455) y el parámetro `CON_RANGO_MAX_DIAS`.
- Un índice sobre `AsientoContable(FechaAsiento, Estado)` antes de producción.
- La verificación en dev con datos reales: los criterios 2 y 3 de #453 y el criterio 2 de
  #454 (al 14-oct-2026).
