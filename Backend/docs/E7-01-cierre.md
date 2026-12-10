# E7-01 (#401) — Cierre: desviaciones de diseño y numeración

Complementa `E7-01-03-04-ventanilla.md` (núcleo, matriz de criterios, idempotencia) con lo que
se entregó distinto del SQL de ejemplo del issue y con la evidencia de cierre.

## 1. Desviaciones respecto al diseño del issue

| Diseño del issue | Implementación | Motivo |
| --- | --- | --- |
| `TipoTransaccion.CodigoProcesamiento`, `Reversable`, `RequierePresencia` | `TipoTransaccion.EsReversible` y `RequierePresencia`; `CodigoProcesamiento` y `PrefijoComprobante` en `TipoTransaccionCanal` | El código de procesamiento y el prefijo dependen del canal (VENT `210000`/`010000`, SIS, ATM), no solo del tipo |
| `ClaveIdempotencia uniqueidentifier` + `HashContenido` | `ClaveIdempotencia varchar(64)` única por (IdCanal, clave); huella y resultado en `ReintentoVentanilla` | Ver §4 de `E7-01-03-04-ventanilla.md` |
| Reemplazar la numeración "mayor más uno" | Comprobante por contador (`SecuenciaComprobante`); secuencial, STAN y RRN diarios con máximo + 1 bajo applock, y `SecuenciaDiaria` como reserva monótona cuando hay comprobante reservado | §2 |
| Reemplazar `DependenciasNoConfiguradas` | Adaptadores reales (`DependenciasDeposito`, `DependenciasRetiro`, `DependenciasSistema`, `DependenciasATM`); `DependenciasNoConfiguradas` queda como respaldo que falla cerrado (501) | Ventanilla resuelve canal (VENT), país (agencia → ciudad → país), procesamiento y movimiento desde los catálogos; sin ellos responde 503 y no mueve dinero |
| Un evento de auditoría por operación | La operación emite su evento (`REGISTRAR_DEPOSITO`, `REGISTRAR_RETIRO`, `TRX_OPERACION`) y el motor contable (E4-01, #642) emite `CON_ASIENTO_AUTOMATICO` en la misma transacción | El asiento tiene su propio objetivo de auditoría (`Contabilidad.AsientoContable`, con `cambios.idTransaccion`) |

## 2. Numeración diaria: máximo + 1 bajo applock

### Cómo funciona (`transacciones/numeracion.py`)

1. `bloquear_numeracion` toma `sp_getapplock 'Transacciones.Numeracion'`: exclusivo, dueño la
   transacción, espera máxima 5 s. Se libera solo con commit o rollback.
2. `siguiente_secuencial` lee `MAX(Secuencial) + 1` de `Transacciones.Transaccion` para
   `FechaSistema` con `UPDLOCK, HOLDLOCK`. Si el histórico tiene un secuencial que no son seis
   dígitos, responde 503 `NUMERACION_NO_DISPONIBLE`: nunca reinicia en silencio.
3. Si la operación reservó comprobante (ventanilla, `reservar_comprobante_ventanilla`),
   `reservar_secuencial_diario` toma el mayor entre `SecuenciaDiaria.UltimoNumero + 1` y el
   máximo + 1, y lo guarda en `SecuenciaDiaria` (`UPDLOCK, HOLDLOCK`).
4. `identificadores_ocupados` comprueba que comprobante, RRN, STAN y secuencial no existan; si
   existen, 503 sin escribir. Por encima de 999999 en el día, 503 `NUMERACION_AGOTADA`.

### Concurrencia

- **Todos** los productores que insertan en `Transacciones.Transaccion` toman el applock antes de
  numerar: núcleo E7-01 (ventanilla y SIS), transferencias (E7-11), cobro de comisión, reversos
  (E7-08), ATM (retiro, reverso, consulta de saldo), créditos (pagos y reverso de desembolso) y
  redención de aportes (E6-09). Las únicas inserciones son `transacciones/repository.insertar_transaccion`
  y `atm/saldo_repository`, y sus llamadores toman el bloqueo.
- Con el applock, dos numeraciones nunca leen el mismo máximo. La lectura con `UPDLOCK, HOLDLOCK`
  bloquea además a un escritor que no use el applock, y `identificadores_ocupados` detiene un
  duplicado antes del `INSERT`.
- Un rollback devuelve el número: el siguiente lee el mismo máximo. El comprobante de ventanilla
  también vuelve, porque `SecuenciaComprobante` se actualiza en la misma transacción.
- Pruebas: `test_numeracion_ventanilla` (en paralelo y tras rollback) y el criterio 8 en
  `test_caj09_exportacion_sql_local.py`.

### Por qué no se reemplazó por un contador puro

El secuencial diario lo comparten productores de varias historias y el histórico migrado. Un
contador exigiría que todos pasen por él y sembrarlo con el histórico; el máximo + 1 bajo applock
da la misma garantía de unicidad sin ese acoplamiento. `SecuenciaDiaria` evita que la ventanilla
reutilice un número aunque el máximo baje.

### Costo y límites conocidos

- La numeración es serial en toda la institución mientras dure cada transacción monetaria. Con
  más de 5 s de espera, la operación responde 503 y puede reintentarse con la misma clave.
- `Transaccion` no tiene índice por `FechaSistema`: el máximo recorre la tabla con bloqueo de rango.
  La unicidad de secuencial, STAN y RRN la garantiza la aplicación (applock + comprobación), no una
  restricción `UNIQUE`; solo `NumeroComprobante` y `RegistroUnico` la tienen.
- Si el volumen lo exige, la mejora es un índice por (`FechaSistema`, `Secuencial`) y restricciones
  únicas, con migración y depuración previa del histórico. No es necesaria para cerrar E7-01.

## 3. Textos de `TipoTransaccion` con "socio"

La tarea de base de datos pide textos sin "socio". El laboratorio no muestra el problema porque su
catálogo lo crean las semillas de prueba (cinco filas sintéticas). Azure conserva el catálogo
heredado, y el verificador de cierre marcó REVISAR en ese control.

El backend no lee `Nombre` ni `Descripcion` de `TipoTransaccion`: toda la lógica usa `CodigoTipo`,
`Naturaleza`, `AfectaSaldo` y `Estado`. La corrección es solo de datos. No cambia códigos, IDs,
relaciones ni comportamiento.

Criterio: se corrige la palabra completa ("socio", "socios", "socia", "socias"). Un fragmento
dentro de otra palabra (p. ej. "socioeconómico") no se toca.

### Diagnóstico de Azure (2026-12-09, solo lectura)

Una sola celda: `Desembolso_Credito.Descripcion` = "Acreditación del crédito en la cuenta del
socio" (varchar(250), SQL_Latin1_General_CP1_CI_AS, bytes `0x41637265…736F63696F`, 0
transacciones históricas). El diagnóstico marcó `usp_AutorizarOperacion` para revisar porque
menciona `Descripcion`. Esa mención es `ProductoRestriccion.Descripcion`, otra tabla. De
`TipoTransaccion`, el autorizador solo lee `Naturaleza` por `CodigoTipo` y `Estado` y la usa en
un join por `CodigoTipo`. El verificador previo del paquete lo comprueba en la base con
`sys.dm_sql_referenced_entities`.

### Migración `202612091900_e7401_textos_tipo_transaccion`

- Pasa ese texto a "Acreditación del crédito en la cuenta del cliente". No toca `CodigoTipo`,
  `Nombre`, banderas, otras filas, `TipoTransaccionCanal` (permisos por canal, incluido SIS) ni
  transacciones.
- Fija el texto anterior y el nuevo por sus bytes. Si el valor actual no es ninguno de los dos,
  se detiene sin escribir (57478). Si el script llega con otra codificación y las tildes
  alteradas, también se detiene (57477) en vez de escribir texto dañado.
- Se detiene si tras el cambio quedaría la palabra en otra fila (57479). Exige el contexto de
  migración (57476).
- Es idempotente. Si el tipo no existe (bases sin el catálogo heredado, como el laboratorio), no
  hace nada. La reversión restaura los bytes anteriores.
- Pruebas:
  - `tests/integration/test_e701_textos_tipo_transaccion_sql_local.py` (12): crea la fila de
    Azure con un permiso SIS dentro de una transacción revertida. Comprueba que solo cambia esa
    celda y que reaplicar o revertir dos veces no cambia nada. Cubre la reversión byte a byte, el
    script sin contexto, los textos desconocidos (sin tildes, espacio final, mayúsculas, editado),
    la reversión sobre un valor desconocido, la fila ausente, otra palabra "socio",
    "socioeconómico" y la codificación alterada en up y down.
  - `tests/unit/test_e701_textos_tipo_transaccion.py` (3, se ejecuta en CI): mapeo exacto del
    diagnóstico, que solo escribe en `TipoTransaccion` y que las protecciones estén presentes.

## 4. Verificación en Azure (2026-12-09)

Verificador de solo lectura (fuera del repositorio):

- Primera ejecución: CooperativaDB 25/26 OK (todas las migraciones, incluida `202612031640` de
  E7-11) y SeguridadDB 7/7 OK.
- Tras `202612091900`: CooperativaDB 26/26 OK y SeguridadDB 7/7 OK.

En la primera ejecución, el único control en REVISAR fue el de los textos con "socio" (§3). Esa
ejecución buscaba la subcadena; el verificador ahora usa el mismo criterio de palabra completa que
la migración.

### Aplicación de `202612091900` en Azure (2026-12-09)

Aplicada en CooperativaDB con el paquete SSMS de cierre (10 → 11 → 12):

- Verificación previa (10): todos los controles en APLICAR; la Descripcion tenía el texto anterior
  exacto.
- Verificación posterior (12): 2/2 OK. La Descripcion tiene los bytes del texto nuevo y no queda la
  palabra "socio" en el catálogo.
- Las tres huellas SHA-256 de 10 y 12 coinciden en los prefijos visibles; los valores completos
  aún no se han comparado. Se conservan los 11 tipos del catálogo, los 8
  permisos por canal y las 0 transacciones de desembolso. `Desembolso_Credito` por SIS sigue con
  `Permitido = 0`.
- Verificador de cierre: **CooperativaDB 26/26 OK** y **SeguridadDB 7/7 OK**.
