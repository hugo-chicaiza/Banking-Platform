# CAJ · Mínimo de apertura y máximo de efectivo por caja

Este documento describe dos límites del efectivo de una ventanilla:

- **Mínimo de apertura:** la dotación INICIAL de una jornada debe alcanzarlo.
- **Máximo:** el efectivo de cada caja no debe superarlo.

Los dos se administran sin cambiar código ni variables de entorno, y cada cambio necesita la
aprobación de otra persona. Rama: `feat/caja-limites-efectivo`. Depende de la fase 1
(PR #700, ventanilla desde catálogos).

## 1. Dónde vive cada valor

| Límite | Dónde | Alcance | Cómo se cambia | Cuándo rige |
|---|---|---|---|---|
| Mínimo de apertura | Parámetro E0-09 `CAJ_MONTO_MINIMO_APERTURA` (Decimal, USD, mínimo 0.01) | Institucional y por agencia. El valor de la agencia prevalece. | `POST /api/v1/parametros/CAJ_MONTO_MINIMO_APERTURA/valores`. Como el parámetro es `EsSensible=1`, responde 202 y el cambio pasa a la cola E1-10. | Desde `vigenciaDesde`, que puede ser una fecha futura |
| Máximo de efectivo | `Caja.CajaFisica.LimiteEfectivoCaja` (ya existía) | Una caja | `PUT /api/v1/caja/cajas-fisicas/{idCajaFisica}/limite-efectivo`, que responde 202 y pasa por la cola E1-10 (`PAR-EDITAR` / `CajaFisica`) | En cuanto otra persona lo aprueba |

**El mínimo:**
- Nace **sin valor** (migración `202612101000`). Mientras no tenga un valor vigente, no se
  exige ningún mínimo.
- Los **$5.000** son la propuesta inicial. No se cargan solos: se ensayan con
  `scripts/sql/caja_limites/verificar_limites_efectivo.sql` (sección 5) y se solicitan por
  la API.
- Un valor del mínimo que no se puede leer responde 503 `CONFIGURACION_INCOMPLETA`. Nunca se
  interpreta como "sin mínimo".

**El máximo:**
- Debe ser mayor que 0, con dos decimales como máximo. La restricción
  `CK_CajaFisica_LimiteEfectivo` ya lo garantizaba en la base de datos.
- Por la API no se puede volver a `NULL`. Una caja sin máximo sigue sin control de exceso,
  como hasta ahora.

## 2. Validación cruzada: mínimo ≤ máximo

**Qué se compara.** El mínimo efectivo de una agencia en una fecha es su valor propio vigente
o, si no lo tiene, el institucional (`minimo_apertura.minimo`, la misma precedencia que
`general.valor`). Ninguna caja activa con máximo puede tener un máximo menor que ese mínimo:

- se revisa **hoy y cada fecha en la que cambia algún valor programado**, en el futuro;
- se revisa también el día siguiente al fin de un valor propio, porque desde ahí vuelve a
  regir el institucional.

| Cambio | Dónde se valida | Error |
|---|---|---|
| Programar o registrar un mínimo (directo o al aprobar) | `general.validar`, con el estado que dejaría `programar` | 422 `MINIMO_SUPERA_LIMITE_CAJA`, con hasta 20 cajas en `bloqueos` |
| Cancelar un mínimo futuro | `mantenimiento.cancelar_futuro`, después del cambio y en la misma transacción | 422 `MINIMO_SUPERA_LIMITE_CAJA` (se revierte) |
| Cambiar el máximo (al solicitar y al aprobar) | `ManejadorLimiteEfectivo` | 422 `LIMITE_INFERIOR_AL_MINIMO` |
| Confirmar una INICIAL con un mínimo mayor que el máximo (no debería ocurrir) | `exigir_minimo_inicial` | 503 `CONFIGURACION_INCOMPLETA` |

**Concurrencia.** Los dos lados toman primero el mismo bloqueo: la fila del parámetro en
`Parametros.Parametro`, con `UPDLOCK, HOLDLOCK`. El orden siempre es parámetro y luego caja.
Además, las cajas se leen con `HOLDLOCK`. Así, la aprobación de un mínimo y la de un máximo
no pueden validarse a la vez contra un estado que la otra está cambiando. La segunda espera
y vuelve a validar con el resultado de la primera.

La cola E1-10 compara además la versión del objetivo al aprobar:
- para el máximo, la caja (agencia, estado y límite);
- para el mínimo, el historial del parámetro.

Si el objetivo cambió desde la solicitud, la aprobación responde 409
`SOLICITUD_DESACTUALIZADA`. La prueba SQL comprueba el bloqueo con una segunda conexión.

**Cajas inactivas.** El máximo de una caja inactiva también se valida al cambiarlo, así ya
cumple el mínimo cuando se reactive. La reactivación o el alta de cajas es CAJ-01 (David). Si
esa historia añade escritura, debe llamar a `minimo_apertura.validar_maximo` con la misma
regla.

## 3. Apertura de la jornada (dotación INICIAL, CAJ-07)

- **Al solicitar una INICIAL:** se compara el monto con el mínimo vigente de la agencia de la
  jornada (fecha de Ecuador, como el umbral de origen de fondos). Es un aviso temprano:
  evita una solicitud que no se podría confirmar. Responde 409
  `DOTACION_INICIAL_INSUFICIENTE` con `montoRequerido`.
- **Al confirmar:** se vuelve a exigir, con el mínimo de ese momento, bajo el bloqueo de la
  jornada y antes de tocar el inventario o la contabilidad. Si no alcanza, la INICIAL no
  se confirma, así que la jornada no puede operar (`DOTACION_INICIAL_PENDIENTE`, sin
  cambios). El cajero pide otra INICIAL por el monto correcto.
- **Sin cambios:**
  - las ADICIONALES no cuentan para el mínimo;
  - el reintento idempotente de una INICIAL ya confirmada responde igual aunque después haya
    subido el mínimo;
  - el control de máximo existente (409 `LIMITE_EFECTIVO_CAJA_EXCEDIDO`) se mantiene.

## 4. Lo que no cambia

**Jornadas existentes:** las que ya confirmaron su INICIAL siguen operando. Un mínimo nuevo
o mayor solo se aplica a las INICIALES que se confirmen después de que entre en vigencia.

**Retiros, devoluciones a bóveda, cuadre y cierre:** no consultan el mínimo ni el máximo.
Pueden dejar la caja por debajo del mínimo.

**Depósitos:** el aviso `excedenteLimiteEfectivo` sigue igual. Avisa del exceso sobre el
máximo y no bloquea.

**Si se reduce el máximo de una caja con la jornada abierta y efectivo por encima del nuevo
límite:**
- el cambio se aprueba igual: solo se compara con el mínimo;
- los depósitos se aceptan y muestran el aviso de exceso;
- una dotación ADICIONAL que deje la caja por encima del nuevo máximo se rechaza, como ya
  ocurría;
- los retiros, las devoluciones a bóveda, el cuadre y el cierre no se bloquean, y son la
  forma de bajar el efectivo.

## 5. Contrato y frontend

Todos los cambios del contrato `contract/caja.json` son aditivos:

- `CajaFisica.montoMinimoApertura` en `GET /caja/cajas-fisicas`: el mínimo vigente hoy en
  la agencia de cada caja, o `null` si no se exige;
- `JornadaActual.montoMinimoApertura` en `GET /caja/jornadas/actual`: el modelo
  `JornadaActual` extiende `Jornada`;
- `PUT /caja/cajas-fisicas/{idCajaFisica}/limite-efectivo`, solo para ADMIN y dentro de su
  alcance de agencia. Responde 202 `SolicitudAceptada`;
- errores nuevos: `DOTACION_INICIAL_INSUFICIENTE` (409, con `montoRequerido`),
  `MINIMO_SUPERA_LIMITE_CAJA` y `LIMITE_INFERIOR_AL_MINIMO` (422, con `bloqueos`) y
  `CAJA_FISICA_NO_ENCONTRADA` (404).

El frontend no se modificó. Revisión de `banking-platform-front` (develop):

- **Mínimo:** se administra ya con el módulo de parámetros (`features/parametros`). La clave
  es un `Decimal` sensible que admite agencia: la pantalla de detalle valida el formato y el
  `ValorMinimo`, permite alcance global, matriz, una o varias agencias y muestra la solicitud
  pendiente (202). La aprobación y la auditoría usan las pantallas de la cola E1-10.
- **Mínimo, mejora:** `toApiError` solo conserva `bloqueos` en un 409; en el 422
  `MINIMO_SUPERA_LIMITE_CAJA` se ve el mensaje pero no la lista de cajas que lo impiden.
- **Máximo:** falta la pantalla. Necesita:
  - una acción "Solicitar cambio de máximo" por caja (ADMIN) que llame al `PUT` con
    `{ limiteEfectivoCaja }` y trate el 202 como solicitud pendiente;
  - mostrar `bloqueos` del 422 `LIMITE_INFERIOR_AL_MINIMO` (mismo ajuste de `toApiError`);
  - en la cola E1-10, una etiqueta para `tipoObjetivo = "CajaFisica"`: hoy se ve
    `CajaFisica: 15` y el comparador genérico con `codigoCaja` y `limiteEfectivoCaja`.
- **Ventanilla (opcional):** `cajaFisicaSchema` y `jornadaSchema` usan `z.object`, así que
  `montoMinimoApertura` se descarta sin romper nada. Para mostrarlo en la apertura hay que
  añadirlo al esquema y tratar `DOTACION_INICIAL_INSUFICIENTE` (409, `montoRequerido` ya se
  lee) en `SolicitarDotacionDialog`.

## 6. Migraciones y scripts (nada se ejecutó en Azure)

| Archivo | Tipo | Qué hace |
|---|---|---|
| `migrations/cooperativa/202612101000_caj_monto_minimo_apertura.up.sql` | Migración idempotente | Define la clave sin `ParametroValor` y exige `SESSION_CONTEXT('migration_database')`. |
| `…202612101000_caj_monto_minimo_apertura.down.sql` | Reversión | Borra la clave solo si nunca tuvo valores; si tiene alguno se detiene (57742). |
| `migrations/seguridad/202612101001_caj_limite_efectivo_evento.up.sql` | Migración idempotente (SeguridadDB) | Cataloga `CAJ_LIMITE_EFECTIVO_ACTUALIZADO` (caja, Sensible) en `Auditoria.TipoEvento`, como los demás eventos de ejecución. Exige `PAR-EDITAR` tal como lo usa el backend (57744). |
| `…202612101001_caj_limite_efectivo_evento.down.sql` | Reversión | Retira el tipo de evento solo si ningún registro de auditoría lo usa. |
| `scripts/sql/caja_limites/verificar_limites_efectivo.sql` | Solo lectura | Definición, valores y vigencias, mínimo efectivo por agencia, cajas frente al mínimo, ensayo de los $5.000 y jornadas abiertas. |

`PAR-EDITAR` ya está en `Seguridad.TransaccionesInterfaz` (cooperativa, `parametros:aprobar`,
ADMIN); el mínimo y el máximo lo reutilizan. `CajaFisica` no cambia: la restricción del
máximo ya existe. Ambas migraciones se prueban con up, down y up.

**Antes de solicitar los $5.000**, ejecute el verificador. Si una caja tiene un máximo menor,
el mínimo se rechaza. Si el máximo es igual a $5.000, la INICIAL tendría que ser exactamente
$5.000 y casi cualquier depósito mostraría el aviso de exceso. Defina primero el máximo de
cada caja.

## 7. Pruebas

- **Unitarias:**
  - `test_minimo_apertura.py`: precedencia por agencia, valores futuros y fin de un valor
    propio, límite exacto, el estado que deja `programar` y los enganches de E0-09;
  - `test_caja_limite_efectivo.py`: mínimo vigente o ilegible, INICIAL, manejador E1-10,
    versión, endpoint y permisos;
  - `test_caj07_minimo_apertura.py`: solicitud y confirmación de la INICIAL frente a la
    ADICIONAL, reintento, CAJ-01 y CAJ-04.
- **SQL de laboratorio** (`CAJ_LIMITES_SQL_LOCAL=1`, con el lanzador protegido), en
  `test_caja_limites_efectivo_sql_local.py`, sobre la exportación institucional dentro de una
  transacción que se revierte. Cubre:
  - la migración, ejecutada dos veces;
  - el rechazo del mínimo por una caja con un máximo menor;
  - el valor propio con fin y su continuación;
  - el rechazo al cancelar un valor futuro;
  - un aumento futuro;
  - la INICIAL frente al mínimo;
  - el máximo rechazado, el aprobado y su aplicación;
  - el bloqueo frente a una segunda conexión.
- **Aprobación de punta a punta** (`E008_LOCAL_MANIFEST`), en
  `test_caja_limites_aprobacion_sql.py`, sobre dos bases locales propias (CooperativaDB y
  SeguridadDB) con la cola E1-10 real y el relevo de auditoría. Para el máximo y el mínimo:
  - la solicitud queda pendiente y no cambia nada;
  - la autoaprobación da 403 `APROBADOR_ES_SOLICITANTE` y deja `APR_AUTOAPROBACION_INTENTO`;
  - un ADMIN sin `parametros:aprobar` no aprueba;
  - otra persona aprueba: el valor se aplica y `Auditoria.EventoDetalle` registra a ambos,
    el antes y el después (y `CAJ_LIMITE_EFECTIVO_ACTUALIZADO` para la caja);
  - un cambio cruzado aprobado mientras la solicitud esperaba la hace fallar (`Fallida`,
    con `LIMITE_INFERIOR_AL_MINIMO` o `MINIMO_SUPERA_LIMITE_CAJA`) sin aplicar nada;
  - up, down y up de ambas migraciones, y el down del mínimo con un valor (57742).
- **SQL de CAJ-07** (`CAJ07_SQL_PROC`), en `test_caj07_doble_custodia_sql_lab.py`, sobre una
  base descartable con el procedimiento institucional:
  - un caso nuevo: una INICIAL pendiente desde antes del mínimo no se confirma, una solicitud
    corta se rechaza sin efectos, una suficiente se confirma y una ADICIONAL no cuenta;
  - el esquema mínimo ahora aplica las migraciones reales de parámetros E0-09 y del
    inventario E7-08;
  - `test_inicial_limite_incluye_movimientos_previos` mantiene su objetivo (el máximo cuenta
    los movimientos previos) con el orden que exige E7-08: primero la INICIAL, luego un
    depósito con su desglose y después las ADICIONALES;
  - se corrigió el esquema mínimo, que ya no coincidía con la base: columnas de
    `CuadreCaja`, `DevolucionesCaja` y `CuentasContables`, y el evento de auditoría del
    asiento.
