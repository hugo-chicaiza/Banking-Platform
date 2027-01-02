# E1-11 (#368) · Feriados nacionales y locales, y calendario contable

Registrar un feriado nacional actualiza `Contabilidad.FechaContable`, no solo el catálogo. El
cálculo del día contable (`fn_IdFechaContable`) y las verificaciones del cierre usan la
columna calculada `EsDiaContable`, que depende de `EsFeriado`; por eso marcar un feriado
mueve el calendario.

**Origen:** se basa en el trabajo de Elizabeth Mendoza en
`feat/backend-e111-operational-parameters` (ab2996e). De ahí vienen los esquemas, las
validaciones, `FERIADO_DUPLICADO` por solape de rangos nacionales, `es_habil` y el evento
`PAR_FERIADO_EDITADO`. Las diferencias están al final.

## Rutas (`/api/v1/parametros`)

- **Roles:** ADMIN, SUPERVISOR y CONTADOR, para leer y escribir.
- **Escrituras:** exigen además la agencia matriz (`exigir_matriz`) y el vínculo
  institucional (`RegistradoPor`).
- **Escribir un nacional** exige además un administrador de plataforma, porque vale para todas las
  cooperativas (#865). Los locales no cambian.

| Ruta | Éxito | Qué hace |
|---|---|---|
| `GET /feriados?anio=` | 200 `Feriado[]` | Feriados nacionales y locales cuyo rango toca el año, por fecha. |
| `POST /feriados` | 201 `Feriado` | Sin `idCiudad`, registra un feriado nacional y marca sus días. Con `idCiudad`, uno local. |
| `PATCH /feriados/{id_feriado}` | 200 `Feriado` | Cambia un feriado. Si es nacional y cambian sus fechas, desmarca los días que salen y marca los que entran. |
| `DELETE /feriados/{id_feriado}` | 204 | Borra la fila (baja física). Si es nacional, antes desmarca sus días. |

**Cuerpo:** `nombre` (hasta 150), `fechaDesde`, `fechaHasta`, y para un traslado
`fechaOriginal` y `motivoTraslado` (hasta 200). El rango es el descanso efectivo.

**Feriado local (PAR-I03, #867):** rige en las agencias de su ciudad, para la atención en caja y
los vencimientos de los créditos ([PAR-I03](PAR-I03-calendario-reglas-series.md)). No toca
`FechaContable`, que es una sola por entidad. Puede coincidir con uno nacional y registrarse en
varias ciudades. Igual que los nacionales, solo cambia días posteriores a la fecha contable vigente.

**Servicio para otros módulos:** `feriados.es_habil(conn, fecha)` lee
`FechaContable.EsDiaContable`, sin ciudad. Devuelve `None` si la fecha no está en el
calendario.

## Nacionales comunes (#865)

Un feriado nacional se registra una vez en `Contabilidad.FeriadoNacional` (`Común`) y cada
cooperativa guarda su copia en `Contabilidad.Feriado`, enlazada con `IdFeriadoNacional`. La copia es
la que marca su `FechaContable`: el cierre, la caja y los créditos la leen igual que antes.

- **En todas o en ninguna.** El alta, el cambio y la baja recorren todas las cooperativas del
  registro, también las inactivas, en una sola transacción. Si una no lo admite, por ejemplo porque
  ya cerró ese día, no se escribe en ninguna y el mensaje empieza con su nombre.
- **`idFeriado` es el de la copia propia**, distinto en cada cooperativa. El `GET` no cambia.
- **Una cooperativa sin calendario** no recibe la copia en ese momento: le llega con la siembra.
- **Los de 2027** los carga la migración `202612301400`, con `RegistradoPor = 0`, junto con el
  calendario de ese año ([AC-02](AC-02-fecha-contable.md)).
- **Auditoría:** queda un solo `PAR_FERIADO_EDITADO`, en la cooperativa de quien actúa, con el
  número de cooperativas.
- **Sin la migración `202612292000`** todo sigue como antes: cada cooperativa registra los suyos y
  no hace falta ser administrador de plataforma.

## Validaciones

Las previas reflejan los CHECK de la tabla, para no llegar a errores de la base:

| Código | Cuándo |
|---|---|
| 422 `CIUDAD_NO_ENCONTRADA` | `idCiudad` no existe. |
| 422 `FERIADO_AMBITO_INMUTABLE` | Un `PATCH` pasa un feriado de nacional a local, o al revés (`CK_Feriado_Ambito`). |
| 422 `RANGO_INVALIDO` | `fechaHasta < fechaDesde` (`CK_Feriado_Rango`). |
| 422 `RANGO_DEMASIADO_LARGO` | Más de 15 días. Acota el recorrido día por día dentro de la transacción. |
| 422 `TRASLADO_INCOMPLETO` | `fechaOriginal` sin `motivoTraslado`, o al revés (`CK_Feriado_Traslado`). |
| 422 `TRASLADO_INVALIDO` | La fecha original cae dentro del descanso trasladado. |
| 422 `CAMBIO_VACIO` | Un `PATCH` sin campos. |
| 404 `FERIADO_NO_ENCONTRADO` | El feriado no existe. |
| 403 `SIN_PERMISO` | Escribir un nacional sin ser administrador de plataforma. |
| 409 `OTRA_COOPERATIVA_LO_IMPIDE` | Un feriado nacional no cabe en otra cooperativa (día cerrado, con movimientos o repetido); el mensaje empieza con su nombre y sigue con el motivo. |
| 503 `COOPERATIVAS_NO_DISPONIBLES` | No se pudo leer el registro de cooperativas; no se escribe nada. |
| 409 `FERIADO_DUPLICADO` | Se solapa con otro feriado nacional (o de la misma ciudad, si es local), un día del rango ya lo marca otro feriado, o se repiten nombre y fecha inicial (`UQ_Feriado_Nombre_Desde`). |

## Calendario

Estos pasos son de los feriados nacionales, en cada cooperativa. Todo ocurre en una transacción, con el
applock de contabilización de cada una tomado. Es el mismo applock del motor, bóveda y el cierre
diario.

1. Se bloquea el feriado y se comprueba el solape con otros nacionales con
   `UPDLOCK, HOLDLOCK`. No hay índice único por fecha.
2. **Días que cambian:**
   - **Quitar:** los que hoy marca el feriado y salen del rango. Son los que apuntan a él
     (`IdFeriado`) y, dentro de su rango anterior, los marcados sin `IdFeriado` (un
     calendario sembrado sin el vínculo).
   - **Agregar:** los del rango nuevo que hoy no son feriado.
3. **Cada día que cambia pasa por `fn_FechaModificable`.** Al primer fallo, 409 con el
   motivo como código: `FECHA_EN_CURSO` (no es posterior al día vigente), `DIA_CERRADO`,
   `PERIODO_CERRADO` o `FECHA_CON_MOVIMIENTOS`.
   - **`FECHA_NO_ENCONTRADA` solo deja pasar los días posteriores a la fecha contable
     vigente:** si un año futuro aún no está en el calendario, el feriado se guarda y lo
     aplica la generación anual ([E4-05](AC-02-fecha-contable.md)). Un día igual o anterior al vigente sin
     calendario responde `FECHA_EN_CURSO`, igual que si no hay fecha vigente. La fecha
     vigente se lee con la misma expresión que usa `fn_FechaModificable`.
   - Las fechas deben estar entre los años 1900 y 9999, los mismos que acepta el `GET`
     (422 `RANGO_INVALIDO`), para que nunca entre un feriado que no se pueda listar.
4. **Se marcan o desmarcan solo los días que existen en el calendario.**
   - Un día ya vinculado no se reescribe. Por eso, cambiar el nombre de un feriado
     pasado no toca el calendario.
   - Un día que ya era feriado sin vínculo solo gana el `IdFeriado`, sin cambiar
     `EsDiaContable`.
5. **En el `DELETE`,** primero se limpian `EsFeriado` e `IdFeriado`, por la FK
   `FK_FechaContable_Feriado`, y luego se borra la fila.

## Auditoría

**Evento:** `PAR_FERIADO_EDITADO` (parametros, Sensible), encolado en la misma
transacción. El detalle lleva `accion=alta|edicion|baja` y `dias_marcados=` o
`dias_desmarcados=`, y los cambios van con el antes y el después.

## Migraciones

- **SeguridadDB:** `migrations/seguridad/202612021100_parametros_feriado_evento.up.sql`
  registra el evento. Tiene la misma definición que la migración de E1-11 de la rama de
  Eli, que no está aplicada. No usa tablas variables.
- **CooperativaDB:** nada. Se usa la tabla `Contabilidad.Feriado` tal como está en dev.
- **Después (PAR-I03):** `202612281800_par_i03_calendario_reglas_series` prepara la tabla para
  feriados por ciudad. Sin ella, la base rechaza los locales. Ver
  [PAR-I03](PAR-I03-calendario-reglas-series.md).

## Diferencias con la rama de E1-11 y lo que queda fuera

- **Baja física** en vez de la columna `Anulado`. La migración `202611301630` de esa rama
  no está aplicada.
- **Roles:** ADMIN, SUPERVISOR y CONTADOR, en vez de solo ADMIN. Lectura sin exigir la
  matriz.
- **Los feriados de ciudad llegaron con PAR-I03 (#867).** `es_habil` sigue sin ciudad: responde
  por el calendario contable.
- **El calendario se actualiza** en lugar de `CALENDARIO_BLOQUEO_NO_COORDINADO`.
- **Fuera de este PR:**
  - `CoberturaFeriado` y `feriados_efectivos` (el puerto de E4-05);
  - los límites de operación;
  - la ruta `GET /feriados/habilidad`;
  - el `ALTER` de `fn_IdFechaContable`.

  Todo eso sigue en las ramas de Eli.
