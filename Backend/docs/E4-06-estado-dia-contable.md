# E4-06 (#384) · PR 1: estado del día contable

Lo que necesita la gestión de feriados: saber si un día está cerrado, impedir asientos en
un día cerrado y una función que diga si un día del calendario todavía se puede cambiar.
El proceso de cierre completo (rutas `/cierres-diarios` y sus cinco verificaciones) va en
el PR 2.

## Qué crea la migración

`migrations/cooperativa/202611302100_contabilidad_cierre_diario.up.sql`, en **CooperativaDB**.
Es un solo lote, en una transacción, con la guarda de `SESSION_CONTEXT('migration_database')`.
Se puede repetir: la tabla se crea solo si falta, y el trigger y la función usan `CREATE OR ALTER`.

| Objeto | Para qué |
|---|---|
| `Contabilidad.CierreDiario` | Una fila por día en cierre. PK `IdFechaContable` (FK a `FechaContable`). `Estado`: `EN_CIERRE` (el cierre empezó) o `CERRADO`. **Sin fila = día abierto.** `FechaInicio` (UTC) e `IniciadoPor` (id interno); `FechaCierre` y `CerradoPor` solo cuando está `CERRADO` (CHECK). Los totales del issue (`NumeroAsientos`, `TotalDebitos`, `TotalCreditos`, efectivo y físico de bóveda, ventanilla y ATM, `Observacion`) van nullable: los llena el PR 2 sin otra migración. |
| `Contabilidad.trg_AsientoContable_DiaCerrado` | `AFTER INSERT, UPDATE, DELETE` en `AsientoContable`. Lee `CierreDiario` con `HOLDLOCK`, por el día de las filas nuevas y viejas. Rechaza con **THROW 56110** si el día está `CERRADO`, o `EN_CIERRE` salvo `Origen = 'CIERRE'` (los asientos del propio cierre). El paso `CONTABILIZADO → REVERSADO` siempre se permite, igual que `trg_AsientoContable_PeriodoAC01`: el reverso de un asiento de un día cerrado se registra en el día vigente. |
| `Contabilidad.fn_FechaModificable(@Fecha date)` | Función en línea que devuelve una fila `(Modificable bit, Motivo varchar(30))`. Ver abajo. |

Para revertir está `…cierre_diario.down.sql`: se detiene si ya hay días en `CierreDiario` y, si no, borra el
trigger, la función y la tabla.

### Cómo aplicarla a mano (DBeaver)

1. Conexión a `CooperativaDB` y un editor nuevo.
2. Primera línea: `EXEC sys.sp_set_session_context @key = N'migration_database', @value = N'CooperativaDB';`
3. Debajo, el `.up.sql` completo. Seleccionar todo (`Ctrl+A`) y ejecutar con `Ctrl+Enter` (no `Alt+X`).
4. Verificar:
   ```sql
   SELECT name, type_desc FROM sys.objects
   WHERE object_id IN (OBJECT_ID(N'Contabilidad.CierreDiario'),
                       OBJECT_ID(N'Contabilidad.trg_AsientoContable_DiaCerrado'),
                       OBJECT_ID(N'Contabilidad.fn_FechaModificable'));
   -- 3 filas: USER_TABLE, SQL_TRIGGER, SQL_INLINE_TABLE_VALUED_FUNCTION
   SELECT * FROM Contabilidad.fn_FechaModificable('2026-12-25');
   ```

`repository.dia_cerrado` tolera una base sin la migración (no hay días cerrados), así que el orden migración →
despliegue no rompe la contabilidad. `fecha_modificable` sí necesita la función.

## Uso desde el servicio de feriados

`repository.fecha_modificable(conn, fecha)` llama a la función y devuelve
`FechaModificable(modificable: bool, motivo: str | None)`. Hay que llamarla **con el applock de contabilización
tomado y dentro de la misma transacción que cambia el calendario**. Así ninguna operación toma ese día entre la
consulta y el cambio (`fn_IdFechaContable` decide la fecha contable con `EsFeriado`).

```python
from datetime import date

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.contabilidad import repository

_MENSAJES = {
    "FECHA_NO_ENCONTRADA": "La fecha no está en el calendario contable.",
    "FECHA_EN_CURSO": "Solo se cambian días posteriores a la fecha contable vigente.",
    "DIA_CERRADO": "El día contable ya está cerrado o en cierre.",
    "PERIODO_CERRADO": "El mes de esa fecha está cerrado.",
    "FECHA_CON_MOVIMIENTOS": "La fecha ya tiene asientos u operaciones registradas.",
}


def marcar_feriado(conn: Connection, fecha: date, id_feriado: int) -> None:
    with conn.begin():
        repository.bloquear_contabilizacion(conn)  # primero el applock, como el motor
        resultado = repository.fecha_modificable(conn, fecha)
        if not resultado.modificable:
            motivo = resultado.motivo or "FECHA_NO_ENCONTRADA"
            raise problema(409, motivo, _MENSAJES[motivo])
        conn.execute(
            text("""
                UPDATE Contabilidad.FechaContable SET EsFeriado = 1, IdFeriado = :feriado
                WHERE Fecha = :fecha
            """),
            {"fecha": fecha, "feriado": id_feriado},
        )
```

Los mensajes y el uso del motivo como código de error son una propuesta: la decisión es del servicio de feriados.

## Motivos de `fn_FechaModificable`

Se evalúan en este orden y se devuelve el primero que falla. Si todo pasa: `Modificable = 1`, `Motivo = NULL`.

| Motivo | Significa |
|---|---|
| `FECHA_NO_ENCONTRADA` | La fecha no está en `Contabilidad.FechaContable`. |
| `FECHA_EN_CURSO` | No es posterior a la fecha contable vigente (`fn_IdFechaContable` con la hora de Ecuador). Cambiar hoy o un día pasado movería operaciones ya fechadas. También aparece si el calendario no tiene fecha vigente. |
| `DIA_CERRADO` | El día tiene fila en `CierreDiario` (`EN_CIERRE` o `CERRADO`). |
| `PERIODO_CERRADO` | Su mes está `CERRADO` en `PeriodoContable`. |
| `FECHA_CON_MOVIMIENTOS` | Alguna tabla referencia ese día: `Contabilidad.AsientoContable`, `Boveda.MovimientoBoveda` y `Caja.SolicitudDotacion` (FK a `FechaContable`), y `Caja.CuadreCaja`, `Transacciones.Transaccion`, `Cuentas.MovimientoTransaccion` y `Credito.CreditoSolicitud` (columna `IdFechaContable`; su FK no está en el repositorio). Al crear la función solo se incluyen las tablas que existen en esa base. |

### Las tablas de `FECHA_CON_MOVIMIENTOS` se fijan al crear la función

La lista de tablas se arma **una sola vez, cuando corre la migración**, y queda escrita dentro de
`fn_FechaModificable`. La función no la vuelve a calcular. Por eso:

- Cubre solo las tablas de la lista que **ya existían** en esa base y **ya tenían la columna** `IdFechaContable`
  cuando se aplicó la migración. Si una de ellas se crea después, la función no la revisa.
- **Una tabla nueva que referencie un día contable obliga a recrear la función.** Eso significa una migración nueva
  que la agregue a la lista y repita el `CREATE OR ALTER FUNCTION`. Hasta entonces, un día con filas solo en esa
  tabla se verá como modificable.
- Para ver qué tablas revisa la función en una base:
  ```sql
  SELECT OBJECT_DEFINITION(OBJECT_ID(N'Contabilidad.fn_FechaModificable'));
  ```

## Errores

| Dónde | Código |
|---|---|
| Trigger `trg_AsientoContable_DiaCerrado` | `THROW 56110` → la API responde **409 `DIA_CERRADO`** (`app/core/api/errors.py`, `_DB_ERRORES`). |
| Motor (alta `generar_asiento` y reverso `reversar`) y bóveda (`contabilizar_boveda`) | Comprueban `repository.dia_cerrado` dentro del applock y responden el mismo **409 `DIA_CERRADO`** antes de llegar al trigger. |
| Guarda de la migración | `THROW 57850` si falta el `SESSION_CONTEXT` o las tablas base. |

El issue define un solo código (`DIA_CERRADO`), y `docs/CAJ-07-doble-custodia.md:72` también lo nombra. Por eso
`EN_CIERRE` responde lo mismo, con un mensaje que cubre los dos casos.

## Queda para el PR 2

El PR 2 (alcance mínimo) está en [E4-06-cierre-diario.md](E4-06-cierre-diario.md); lo que sigue pendiente se lista allí. Lista original:

- Rutas `GET /contabilidad/cierres-diarios/pendiente`, `POST /contabilidad/cierres-diarios` y `GET /contabilidad/cierres-diarios`, con su contrato.
- Las cinco verificaciones del issue y `409 CIERRE_BLOQUEADO`; conectar `Contabilidad.usp_ValidarCierreDiario` (E6-05) como paso.
- Cierre en orden (`409 DIA_ANTERIOR_ABIERTO`) y **la fecha de inicio del primer cierre**: con días anteriores sin fila, hay que decidir desde qué día se exige el orden.
- **Reintento de un cierre que quedó `EN_CIERRE`** (proceso interrumpido): continuar, o cancelar y borrar la fila, con su permiso y su auditoría. Mientras tanto, un día `EN_CIERRE` bloquea todo salvo `Origen = 'CIERRE'`.
- Los asientos del propio cierre (`Origen = 'CIERRE'`): `dia_cerrado` hoy rechaza también los días `EN_CIERRE`; el paso de devengo los tendrá que permitir.
- **Asientos manuales (#554)**: la aprobación (`asientos_manuales.error_bd`) y el alta y la edición de borradores (`service._error_bd_asiento`) ya traducen `56110 → 409 DIA_CERRADO` en esa rama. Falta que el cierre exija que no queden borradores ni pendientes del día, porque un borrador queda atado a su día y a su mes.
- Feriados por ciudad: `Contabilidad.Feriado` tiene `IdCiudad`, pero `FechaContable.EsFeriado` es una sola marca por fecha.

## Pruebas

- `tests/unit/test_cierre_diario_migracion.py`: lee el texto del SQL y comprueba la guarda, la tabla, las columnas, el trigger (condiciones, excepción del reverso y `HOLDLOCK`), la función (motivos en orden y tablas cubiertas), que 56110 no lo usa otra migración, y la reversión.
- `tests/unit/test_cierre_diario.py`: con conexión simulada, `dia_cerrado` y `fecha_modificable`; el 409 en el motor, el reverso y bóveda, dentro del applock; y la traducción del THROW 56110.
- Pendiente: ejecutar la migración en la base de desarrollo y probar el trigger y la función con datos reales. No se hizo, porque este trabajo no se conecta a ninguna base.
