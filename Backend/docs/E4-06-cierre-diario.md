# E4-06 (#384) · PR 2: cierre diario (alcance mínimo)

Cierra un día contable cuando pasan sus verificaciones. Este PR desbloquea E6-05 (#394):
un descalce entre el saldo retenido y las retenciones activas detiene el cierre. Se apoya
en el PR 1 ([E4-06-estado-dia-contable.md](E4-06-estado-dia-contable.md)), que trae
`Contabilidad.CierreDiario` y el trigger `trg_AsientoContable_DiaCerrado` (THROW 56110).

## Rutas

Las dos rutas están en `/api/v1/contabilidad`.

- **Roles:** CONTADOR, ADMIN y SUPERVISOR.
- **Matriz:** como todo el módulo, exigen la agencia matriz (`exigir_matriz`).
- **Vínculo:** el `POST` exige además el vínculo institucional (`exigir_id_interno`).
- **Catálogo:** las funciones son `contabilidad.cierre.consultar` y `contabilidad.cierre.cerrar`, en la sección `contabilidad.fecha`.

| Ruta | Éxito | Qué hace |
|---|---|---|
| `GET /cierres-diarios/pendiente` | 200 `CierrePendiente` | El día que toca cerrar y el resultado de cada verificación, sin escribir. `puedeCerrar` es falso si alguna falló. `fecha` es null si no hay día por cerrar. |
| `POST /cierres-diarios` `{ "fecha": "YYYY-MM-DD" }` | 201 `CierreDiario` | Cierra el día: registro, totales y resultado de los pasos. |

El historial (`GET /cierres-diarios`) va después.

## Qué día se cierra

1. **La fecha debe estar en el calendario** (404 `FECHA_NO_ENCONTRADA`) **y ser contable**
   (409 `DIA_NO_CONTABLE`). Los días no contables (feriados y fines de semana) no se cierran
   y no cuentan para el orden.
2. **No se cierra el día en curso ni uno futuro** (409 `DIA_EN_CURSO`). El día en curso es
   el de `fn_IdFechaContable`, con la regla de corte de AC-02.
3. **Un día ya cerrado** responde 409 `DIA_YA_CERRADO`. También lo responde si otro cierre
   del mismo día gana la carrera (clave duplicada).
4. **Orden:**
   - **Primer cierre** (tabla vacía): se puede cerrar cualquier día contable pasado.
     `pendiente` propone el último día contable anterior al vigente.
   - **Después:** cada cierre exige que estén cerrados los días contables entre el último
     cerrado y el que se cierra (409 `DIA_ANTERIOR_ABIERTO`).
   - **Días anteriores al último cierre:** se consideran anteriores al sistema y ya no se
     cierran (409 `DIA_ANTERIOR_AL_INICIO`).

## Verificaciones

Son un registro ampliable: `cierre_diario.PASOS` y `registrar_paso`.

- **Qué hace un paso:** recibe la conexión y el día, y devuelve `OK`, `FALLIDO` o
  `NO_DISPONIBLE`.
- **`NO_DISPONIBLE`:** la vista o la tabla que usa no existe en esa base. Se informa y no
  bloquea.
- **Se corren todos**, para informar la lista completa.
- **Si alguno falla:** 409 `CIERRE_BLOQUEADO`, con `bloqueos` (una línea por paso fallido:
  `CODIGO: detalle`).

| Paso | Qué revisa | Fuente |
|---|---|---|
| `TRANSACCIONES_SIN_ASIENTO` | Transacciones del día sin asiento. | `Contabilidad.vw_TransaccionesSinAsiento WHERE IdFechaContable = @d`, igual que `usp_ValidarCierreDiario`. La vista no está en el repositorio: se usa como caja negra y, si no existe, el paso queda `NO_DISPONIBLE`. |
| `JORNADAS_ABIERTAS` | Jornadas de caja `ABIERTA` del día o de días anteriores. | `Caja.JornadasCaja` no tiene `IdFechaContable`: su día se calcula con `fn_IdFechaContable(FechaHoraApertura)`. El valor `ABIERTA` es el que usa `caja/repository.py`. |
| `ASIENTOS_SIN_CONTABILIZAR` | Asientos del día en `BORRADOR` o `PENDIENTE_APROBACION`. | `AsientoContable` por `IdFechaContable`. Tras el cierre, el trigger ya no deja aprobarlos ni editarlos. |
| `RETENIDOS` (E6-05) | Cuentas con saldo retenido distinto de sus retenciones activas. | `Cuentas.vw_RetenidoDescuadrado`, que es global y no por día. No se llama a `usp_ValidarCierreDiario`. |
| `CUADRE_DEL_DIA` | Que los débitos y los créditos contabilizados del día sumen lo mismo. | `AsientoContable` `CONTABILIZADO` o `REVERSADO`. Lo exige también `CK_CierreDiario_Cuadre`; este paso lo explica antes de que falle el `INSERT`. |
| `SEGURO_DEPOSITOS` (E4-09) | Solo el último día contable del mes: que estén los parámetros, las cuentas y las plantillas del Seguro de Depósitos. | Es el primer paso que escribe: su `aplicar` registra la prima y el ajuste de no cubiertos al cerrar el día, antes de los totales. Ver [E4-09-seguro-depositos.md](E4-09-seguro-depositos.md). |

**Pasos que escriben:** un `Paso` puede traer `aplicar(conn, dia, contexto)`. Solo corre en
`cerrar`, después de que todas las verificaciones pasan y antes de calcular los totales,
en la misma transacción. Nunca corre en `GET /pendiente`.

**Diferidos:** el efectivo contable igual al físico por custodio, la conciliación de
efectivo y las solicitudes de dinero pendientes. Mientras tanto, los totales de efectivo de
`CierreDiario` quedan en NULL.

## Transacción y concurrencia

Todo ocurre en una sola transacción:

1. Comprueba que el día existe, es contable y ya terminó. Un intento de cerrar el día en
   curso se rechaza aquí, sin desviar ninguna operación.
2. Reserva el día (`bloquear_dia_contable`). Espera hasta 10 segundos a las operaciones que
   ya lo fijaron; las que llegan desde ese momento toman el siguiente día contable.
3. Toma el applock de contabilización. Es exclusivo, así que espera a que terminen el
   motor, bóveda y las aprobaciones de asientos en curso, y las detiene hasta el commit.
4. Valida el día y su orden, y bloquea su fila con `UPDLOCK, HOLDLOCK`.
5. Corre los pasos.
6. Si todos pasan, inserta el día **directamente como `CERRADO`**, con `NumeroAsientos`,
   `TotalDebitos` y `TotalCreditos`.

Si un paso falla, la transacción termina sin escribir nada. No hay `EN_CIERRE`: llegará,
con su reintento, cuando haya pasos que escriban asientos (los devengos de E6-13 y E9-13).

### Operaciones mientras se cierra el día (PAR-I03, #868)

El cierre no rechaza operaciones. Cada una elige su día contable y lo retiene en un solo
paso, con `fijar_fecha_contable` (ver [AC-02](AC-02-fecha-contable.md)):

| La operación llega… | Fecha real | Fecha contable |
|---|---|---|
| antes que el cierre | D | D. El cierre la espera y la cuenta en sus totales. |
| con el cierre de D en curso | D | el siguiente día contable abierto |
| con D ya cerrado o en `EN_CIERRE` | D | el siguiente día contable abierto |

- Son bloqueos de SQL Server por entidad y por día: compartido para las operaciones y
  exclusivo para el cierre. Cerrar D no bloquea el día D+1.
- La operación nunca espera por el día (`@LockTimeout = 0`), así que no puede formar un
  interbloqueo con el cierre.
- Mientras el cierre está en curso, la operación sí espera el applock de contabilización,
  hasta 10 segundos; si no lo consigue, recibe 503 `CONTABILIZACION_OCUPADA`. Para acortar
  esa espera, el cierre tiene que trabajar por lotes, que es otra historia (#1305).
- Una operación que retiene D cuando el cierre lo pide puede hacer que el cierre reciba el
  mismo 503 a los 10 segundos. No queda nada escrito y se puede repetir.

**Criterio 4 (ASVS 2.3.4):** el trigger del PR 1 lee `CierreDiario` con `HOLDLOCK` dentro
de la transacción de cada operación, y rechaza con 56110, es decir, 409 `DIA_CERRADO`, un
asiento que aun así llegue a un día cerrado. Queda como última defensa: lo que registra con
`fijar_fecha_contable` no llega ahí.

## Auditoría

| Evento | Cuándo | Cómo |
|---|---|---|
| `CON_CIERRE_DIARIO` | Día cerrado | Se encola en la transacción del cierre (`EnTransaccion = 1`), con `asientos=`, `debitos=` y `creditos=`. Los rechazos por día u orden quedan con este código como `Fallido`. |
| `CON_CIERRE_BLOQUEADO` | Alguna verificación falló | Best-effort después de la transacción, que no escribió nada (`EnTransaccion = 0`). Lleva `fecha=` y `pasos=` con los códigos fallidos. |

## Migraciones

- **SeguridadDB:** `migrations/seguridad/202612021000_contabilidad_cierre_diario_eventos.up.sql`
  registra los dos eventos en `Auditoria.TipoEvento`. No usa tablas variables.
- **CooperativaDB:** nada. La tabla del PR 1 ya tiene las columnas.

## Pendiente

- Probar en dev, con datos reales, el cierre de un día: con una jornada abierta, con un
  asiento manual pendiente, con un retenido descuadrado, y la concurrencia con una
  operación en curso.
- Historial `GET /cierres-diarios`; efectivo por custodio; conciliación de efectivo;
  solicitudes pendientes.
- `EN_CIERRE` con su reintento o cancelación, y los asientos del propio cierre
  (`Origen = 'CIERRE'`), cuando lleguen los devengos.
- El permiso `CON-CIERRE-DIARIO` del issue es hoy la función del catálogo, con rol fijo. No
  hay permiso de WorkOS (`con-...`). Si se quiere en WorkOS, hay que crearlo allí,
  agregarlo a `permisos.py` y pasar el `POST` a `require_permiso`.
