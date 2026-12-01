# CON-03 eliminar: baja física de cuentas contables

`DELETE /api/v1/contabilidad/cuentas-contables/{idCuentaContable}` borra una cuenta
**creada por error y nunca usada**. Si la cuenta ya tiene historia, se usa la baja
lógica que ya existe: `PATCH .../estado` con `Inactivo`.

## Quién y cómo

- **Roles:** CONTADOR, ADMIN y SUPERVISOR, los mismos de `contabilidad.cuentas.eliminar`
  en `seguridad/funciones_catalogo.py`. Cualquier otro rol recibe 403 `SIN_PERMISO`.
- **Matriz y vínculo:** igual que en la edición, se exige la agencia matriz
  (`exigir_matriz`, 403 `ACCESO_EXCLUSIVO_MATRIZ`) y el vínculo institucional
  (`exigir_id_interno`, 403 `USUARIO_INTERNO_NO_VINCULADO`).
- **Aprobación:** no hay, porque el alta tampoco pasa por aprobación. Si después el
  alta pasa por aprobación, la baja irá con ella. El 202 sigue documentado para
  ese momento.
- **Éxito:** 204 sin cuerpo.

## Reglas

Todo ocurre en una sola transacción, en este orden:

1. **Bloqueos.** Primero se bloquea la cuenta superior y después la cuenta, las dos
   con `UPDLOCK, HOLDLOCK`. Es el mismo orden del alta, así un alta y una baja bajo
   el mismo padre no se bloquean en cruz.
2. **Validaciones:**

| Código | Cuándo |
|---|---|
| 404 `CUENTA_NO_ENCONTRADA` | La cuenta no existe, o la borró otra petición. |
| 409 `CUENTA_DEL_REGULADOR` | `EsCatalogoRegulador = 1`, o el código no tiene 8 ni 10 dígitos. Es la misma regla de la edición: los niveles 1, 2, 4 y 6 son estructura del catálogo SEPS aunque no tengan la marca, y el catálogo solo cambia por importación. |
| 409 `CUENTA_CON_SUBCUENTAS` | Tiene cuentas hijas. |
| 409 `CUENTA_CON_SALDO` | `Saldo <> 0`. |
| 409 `CUENTA_EN_USO` | Tiene filas en `MovimientosContables`, en `AsientoManualLinea` (borradores de asientos manuales) o en `Boveda.SolicitudMovimientoBoveda.IdCuentaTransito`. También responde así si la base devuelve el error 547 (FK) al borrar. |
| 409 `CUENTA_PARAMETRIZADA` | La usan `PlantillaAsientoDetalle`, `PlantillaBoveda` (débito o crédito), `CuentaProducto`, `Credito.Seguro`, `Credito.Impuesto`, `Transacciones.CategoriaServicio` o `E201.LineaReclasificacion`. |

3. **Borrado.** `DELETE` de la fila.
4. **Cuenta superior.** Es la regla contraria al alta: si la superior queda sin hijas,
   sin movimientos y con saldo 0, vuelve a ser imputable (`EsImputable = 1`).
   - El alta hace lo inverso: desmarca la superior imputable sin movimientos ni
     saldo antes de insertar la hija.
   - El `UPDATE` vuelve a comprobar en la base que no queden hijas.

Las tablas que pueden no existir en una base se consultan solo si existen
(`OBJECT_ID`). Es el caso de `AsientoManualLinea`, que llega con el #554, y de
`E201.LineaReclasificacion`, que se crea con los scripts de E2-01. Si otra
transacción referencia la cuenta entre las validaciones y el `DELETE`, la FK lo
detiene: error 547 → `CUENTA_EN_USO`.

## Auditoría

- **Evento:** `CON_CUENTA_ELIMINADA` (contabilidad, Sensible). El éxito se encola en
  la misma transacción del `DELETE`, igual que `CON_CUENTA_CREADA` y
  `CON_CUENTA_ESTADO`.
- **Detalle:** `cuenta=<id> codigo=<código>`. Si la superior se volvió a marcar, se
  agrega `padre_marcado=<id> padre_es_imputable=0->1`.
- **Fallos:** se registran como en las demás escrituras: best-effort, con el código
  de error como motivo.

## Migración

`migrations/seguridad/202612012200_contabilidad_cuenta_eliminada.up.sql` registra el
evento en `Auditoria.TipoEvento`. Sin ella, la baja funciona, pero el relevo no
encuentra el evento en el catálogo y se pierde. Hay que aplicarla antes de desplegar.
No usa tablas variables.

CooperativaDB no necesita ninguna migración.
