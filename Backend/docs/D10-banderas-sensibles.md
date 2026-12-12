# D10 · Banderas de ventanilla con aprobación independiente

Estado: implementado y probado en local, **sin aplicar en Azure**, sin activar ninguna
bandera y sin cargar valores institucionales. Falta integrar, migrar, desplegar y
certificar.

## Qué cambia

- Cinco banderas pasan a `EsSensible=1`: `FUNCION_CAJA_APORTE`, `FUNCION_CAJA_DEPOSITO`,
  `FUNCION_CAJA_PAGO_REDENCION`, `FUNCION_CAJA_RETIRO` y `FUNCION_TRANSACCION_REVERSO`.
  No cambian sus valores, su historial ni `AdmiteAgencia`.
- Nueva bandera `FUNCION_CAJA_TRANSFERENCIA` (E7-11): sensible, por agencia y apagada
  (`'false'` global desde 2026-01-01). El backend la consulta en la agencia de origen (la
  del cajero), en el envío directo y en la ejecución aprobada por E0-08. La cuenta
  destinataria conserva sus validaciones (cuenta operable, recepción VENT, autorización).
- **PAR-CANCELAR.** `DELETE /api/v1/parametros/{clave}/valores/{id}` sobre un parámetro
  sensible ya no cancela: responde `202` con `idSolicitud` y otra persona con
  `parametros:aprobar` lo aprueba. Sobre uno no sensible sigue respondiendo `204`.
- **Ejecución diferida.** El reverso aprobado (`TRX-REVERSAR`) vuelve a consultar
  `FUNCION_TRANSACCION_REVERSO` al ejecutarse; antes solo se consultaba al solicitarlo.
- **Scripts.** Ningún script de SSMS enciende, apaga ni cancela banderas sensibles
  (sección «Scripts operativos»).
- No cambian: las banderas ATM ni `FUNCION_PARAMETRO_APROBACION` (marcador inerte: siempre
  responde `404`). `FUNCION_CAJA_HORARIO` y `FUNCION_COMISION_IMPUESTO` ya eran sensibles.

## Quién cambia una bandera o cancela un valor sensible

Un ADMIN lo solicita por la API de parámetros: `POST .../parametros/{clave}/valores`
(`PAR-EDITAR`) o `DELETE .../parametros/{clave}/valores/{id}` (`PAR-CANCELAR`). Las dos
responden `202`. Otra persona lo aprueba en la bandeja E0-08. La política no cambia:

| Caso | Resultado |
| --- | --- |
| El solicitante aprueba su propia solicitud | `403 APROBADOR_ES_SOLICITANTE` (auditado) |
| Otro usuario con `parametros:aprobar` y alcance (ADMIN o SUPERVISOR) | Aprobada y aplicada |
| Usuario sin `parametros:aprobar` (SUPERVISOR o ADMIN) | `403 SIN_PERMISO` |
| SUPERVISOR de otra agencia, o ADMIN con CAJERO sin esa agencia | `404 SOLICITUD_NO_ENCONTRADA` |

Los permisos son los efectivos de WorkOS en el momento de aprobar. Un ADMIN sin los roles
CAJERO ni ASESOR tiene alcance sobre todas las agencias. Antes de activar una bandera
debe existir al menos una persona, distinta del solicitante, con `parametros:aprobar` y
alcance sobre la agencia.

## PAR-CANCELAR

Reutiliza E0-08, el permiso `parametros:aprobar`, los roles de `PAR-EDITAR` y el evento
existente `PAR_VALOR_CANCELADO` (con `idSolicitud`, solicitante y aprobador).

- **Al solicitar:** el parámetro debe ser sensible (si no, `409 APROBACION_NO_REQUERIDA`).
  El valor debe existir en el alcance pedido (`404 VALOR_NO_ENCONTRADO`), estar activo
  (`409 VALOR_CANCELADO`) y ser futuro (`409 VALOR_YA_VIGENTE`), y la cadena debe ser
  coherente (`409 CADENA_VIGENCIAS_INVALIDA` o `VIGENCIA_DESACTUALIZADA`). Se congela la
  versión del parámetro (definición e historial del alcance).
- **Exclusión:** mientras haya una `PAR-EDITAR` o una `PAR-CANCELAR` en curso sobre la
  misma clave y alcance, la otra responde `409 SOLICITUD_YA_PENDIENTE`. La comprobación se
  hace con `UPDLOCK, HOLDLOCK` en SeguridadDB, así que dos solicitudes simultáneas no
  pueden crearse a la vez.
- **Al aplicar:** con el bloqueo de la definición se vuelven a validar la sensibilidad, la
  versión (`409 SOLICITUD_DESACTUALIZADA`), el alcance del aprobador y la fecha. Si el
  valor ya entró en vigor (`409 VALOR_YA_VIGENTE`), la solicitud queda `Fallida`, sin
  tocar nada y sin reintentos.
- **Efecto:** el valor queda `Estado='C'`; no se borra ninguna fila. El valor anterior
  recupera su fin (hasta el siguiente valor, o el fin original si no hay siguiente) y el
  siguiente se enlaza al anterior.
- **Recuperación:** el comprobante de E0-08 (`Seguridad.AprobacionAplicada`) impide aplicar
  dos veces. Una solicitud que quedó `Aprobada` tras aplicarse se cierra sin repetir el
  efecto ni el evento.
- **Rechazo o cancelación:** no modifican ningún valor.

## Seguridad de la ejecución

- **Operaciones de ventanilla** (depósito, retiro, aporte, redención y transferencia):
  consultan su bandera antes de validar, registrar o contabilizar. También la consultan
  cuando se ejecutan aprobadas por E0-08 (`CAJA-MONETARIA`): pasan por el mismo núcleo, y
  si la bandera está apagada la solicitud queda `Fallida` sin efectos.
- **Reverso:** consulta su bandera al solicitarlo y otra vez al ejecutarlo (D10). Un
  reverso pendiente que se aprueba con la bandera apagada queda `Fallida` sin efectos.
- **Repetición idempotente:** con la bandera apagada, la repetición de una operación ya
  registrada devuelve su comprobante. Exige el mismo tipo, cuenta, monto, cuerpo (huella),
  agencia, jornada y cajero; si algo difiere, responde `409 REGISTRO_UNICO_REUTILIZADO`.
  Una operación nueva sigue respondiendo `404 FUNCION_NO_DISPONIBLE`, aunque el catálogo
  esté incompleto.
- **Lo que no se bloquea:** cuadre, conteo, devolución de efectivo, autorización de
  diferencias, cancelación y cierre de jornada no consultan ninguna bandera.
- **E9-09, decisión institucional pendiente (sin cambios en D10):** el pago de crédito en
  efectivo (`CRE-EFECTIVO`, `CRE-CUOTA-EFECTIVO`) y su reverso supervisado son de E9-09 y
  conservan su comportamiento. Envuelven su ejecución en `funcion_pendiente`, que solo
  consulta la bandera cuando la rama devuelve 501: no dependen de `FUNCION_CAJA_DEPOSITO`
  ni de `FUNCION_TRANSACCION_REVERSO`, y apagar esas banderas no los detiene. Tienen sus
  propios controles de crédito. Si deben depender de las banderas de ventanilla lo decide
  la institución con el responsable de E9-09; D10 no lo cambia. La prueba
  `test_funcion_pendiente_no_es_un_control_de_bandera` deja fijo el comportamiento actual.

## Scripts operativos

- `configurar_azure_e703_deposito.sql` y `configurar_azure_e704_retiro.sql` se niegan
  (`57807`) a escribir cualquier clave sensible. El depósito se configura con
  `@HabilitarDeposito = NULL` (solo `CAJ_MONTO_ORIGEN_FONDOS` y, si aplica, las series).
  El retiro ya no tiene nada que configurar por script.
- `configurar_e702_horarios.sql` y `configurar_e705_impuesto.sql`: `ACTIVAR` y `APAGAR` se
  rechazan (`57967` y `57968`). La nueva acción `COMPROBAR` hace las mismas validaciones
  que hacía `ACTIVAR`, sin escribir nada, y muestra el cuerpo de la solicitud
  `PAR-EDITAR`. `CARGAR` conserva el acta, las dos personas y las validaciones contables,
  pero solo sirve para la carga inicial:
  - se niega si la clave tuvo algún valor, en cualquier alcance o estado (cancelados
    incluidos), o si la comisión tuvo algún tratamiento. Así no sustituye un valor
    aprobado, no reemplaza uno cancelado y no pone un horario de agencia encima del
    institucional;
  - solo admite las nueve claves `CAJ_HORARIO_*` (e702) y
    `TRX_IMPUESTO_COMISION_PORCENTAJE` (e705): nunca una bandera;
  - el valor empieza después de hoy y nace sin cadena previa; no cierra, cancela ni
    modifica filas existentes;
  - deja el evento `PAR_VALOR_REGISTRADO` (el mismo de la API) con el acta, quien registra y
    quien aprueba; el `IdSolicitud` negativo identifica el acta;
  - bloquea la definición y el rango de valores: dos cargas simultáneas o una carga y una
    aplicación E0-08 se serializan, y la segunda se niega.

  Los cambios posteriores pasan por E0-08 (`PAR-EDITAR`, `PAR-CANCELAR` o `PAR-COMISION`).
- `configurar_e710_aportes.sql` y `configurar_e711_vent.sql`: si la bandera de la fila es
  sensible y no tiene ningún `'true'` vigente ni programado, la fila VENT queda
  `Permitido=1` (nueva o existente). Desde entonces la bandera es el único control. Sin
  D10, o con la bandera encendida, la fila no cambia.
- **Intercalación:** `Parametros.Parametro.Clave` es `Latin1_General_100_BIN2` en la
  migración de estructura y `SQL_Latin1_General_CP1_CI_AS` en bases antiguas. Las tablas
  variables toman la intercalación de la base. Toda comparación de sus columnas con `Clave`
  fija `COLLATE Latin1_General_100_BIN2`. En `e703` se corrigieron tres comparaciones
  previas que en una base BIN2 fallaban al compilar (error 468). Las pruebas ejecutan los
  seis scripts en una copia CI_AS y en otra con `Clave` y `TipoDato` en BIN2.

## Migraciones

SHA-256 del contenido en el repositorio (finales de línea LF).

| Orden | Base | Archivo | SHA-256 |
| --- | --- | --- | --- |
| D1 | CooperativaDB | `202612121400_d10_banderas_ventanilla_sensibles.up.sql` | `b355fe79ccdc6e221d746680c869935619f92897882cdec9d0a555a8fba37128` |
| D2 | CooperativaDB | `202612121410_d10_funcion_caja_transferencia.up.sql` | `50a66bcb5f1b94d560e0951516227dd0e400260c67231434a054127c0c830f05` |
| D3 | SeguridadDB | `202612121420_d10_par_cancelar.up.sql` | `932f3de91f2ff08a2c8a7af39d18ce5d2e6d76424c4e10686a3e3e5e6c831588` |
| — | CooperativaDB | `202612121400_d10_banderas_ventanilla_sensibles.down.sql` | `d2641dffbd054bb8b7a89c6ead378b5364a9c3700b85b98bd54de8d52873666f` |
| — | CooperativaDB | `202612121410_d10_funcion_caja_transferencia.down.sql` | `34e2ea28a051d2391e65791a02bf56e7644e13ccb4f779b6689916b3debbf35e` |
| — | SeguridadDB | `202612121420_d10_par_cancelar.down.sql` | `6fcfc1e0f70bbafd856cbcfa047567d2bcf78c17f7e7889a3541b2458ff26912` |
| Verificador | CooperativaDB | `scripts/sql/verificacion/d10_banderas_sensibles.sql` | `f5137ba1da714388f9c636ab73f3bfa31159a484e165e171ba80b480a653385a` |
| Verificador | SeguridadDB | `scripts/sql/verificacion/d10_solicitudes_en_curso.sql` | `6f9c79b4a0907cc3131b057aa6011b6147a1e0e5f521d3fecd4eb12c8c68d708` |
| Reversión | SeguridadDB | `scripts/sql/d10/reversion_congelar_seguridad.sql` | `6e722dd7538bc6e531728904d423940881441b8c7b7f8aecb1a901727a28657c` |

Todas confirman la base con `SESSION_CONTEXT(N'migration_database')`, corren en una
transacción, son idempotentes y bloquean lo que revisan (`UPDLOCK, HOLDLOCK`). Ninguna
reversión borra solicitudes, eventos ni historial.

| Código | Significado |
| --- | --- |
| 57230 / 57236 / 57240 | Base no confirmada o falta el catálogo |
| 57231 | Una de las cinco banderas tiene un valor programado para después de hoy: entraría en vigor sin aprobación. Cancelarlo antes |
| 57232 | Falta alguna de las cinco banderas o no es `Booleano` |
| 57237 | `FUNCION_CAJA_TRANSFERENCIA` ya existe con otras propiedades |
| 57241 | `PAR-CANCELAR` existe con otra definición, o falta el evento `PAR_VALOR_CANCELADO` |
| 57233 / 57238 | Reversión sin base confirmada |
| 57234 / 57235 | Reversión de D1 negada: hay valores aprobados (incluidos los ya cancelados) o programados a futuro |
| 57239 | Reversión de D2 negada: la bandera tiene cualquier valor además del inicial |
| 57242 | Reversión de D3 negada: existe alguna solicitud o comprobante `PAR-CANCELAR` |
| 57243 | Reversión de D1 o D2 negada: falta la constancia de SeguridadDB o tiene más de 60 minutos |
| 57244 | Script de reversión: base no confirmada, nada que congelar, sin congelar o con solicitudes en curso |

**Concurrencia y reversión.**

- **D1 y la API:** D1 y la API de parámetros bloquean la misma definición. Si D1 confirma
  antes, la API ve la clave sensible y usa la cola. Si una programación directa confirma
  antes, D1 se detiene con 57231.
- **Reversión de D1 o D2: precondición obligatoria.** No puede haber solicitudes
  `PAR-EDITAR` ni `PAR-CANCELAR` en curso sobre las seis banderas. Procedimiento, en una
  ventana de mantenimiento avisada:
  1. En SeguridadDB, `scripts/sql/d10/reversion_congelar_seguridad.sql` con `CONGELAR`:
     pone `PAR-EDITAR` y `PAR-CANCELAR` en `'I'`. El servicio E0-08 lee esa fila con
     `UPDLOCK, HOLDLOCK` al solicitar y al aprobar: las solicitudes que se estaban creando
     terminan antes y desde entonces nadie crea ni aprueba cambios de parámetros (`503`).
     Rechazar, cancelar y recuperar lo ya aprobado sigue funcionando.
  2. Resolver lo que aparezca en curso (rechazar, cancelar o terminar).
  3. El mismo script con `CONSTANCIA` (solo lectura): exige el congelamiento y cero
     solicitudes en curso, y devuelve la constancia `D10|<UTC>|<última solicitud>`.
  4. En CooperativaDB, antes del down:
     `EXEC sys.sp_set_session_context N'd10_constancia_seguridad', N'<constancia>';`. El
     down se niega (`57243`) sin ella o si tiene más de 60 minutos.
  5. `d10_banderas_sensibles.sql`: el resultado 6 (historial) igual que antes.
  6. `DESCONGELAR` y `d10_solicitudes_en_curso.sql`: `PAR-EDITAR` en `LISTO`.
- **Límites de la comprobación entre bases.** CooperativaDB no puede consultar SeguridadDB:
  el down solo comprueba la forma y la antigüedad de la constancia, con 5 minutos de
  tolerancia entre relojes. Es una prueba de procedimiento, no una garantía técnica. Lo que
  impide la carrera es mantener el congelamiento desde `CONSTANCIA` hasta después del
  down. Si alguien falsificara la constancia, la versión del objetivo seguiría impidiendo
  aplicar una solicitud desactualizada (`SOLICITUD_DESACTUALIZADA`). Esa es una defensa
  adicional, no el mecanismo de reversión. Las dos situaciones tienen prueba.

**Verificadores de solo lectura.**

| Comprobación | Verificador y resultado |
| --- | --- |
| Valores futuros incompatibles | CooperativaDB, 2 (`INCOMPATIBLE`, `SIN_APROBACION`, `APROBADO`) |
| Las seis banderas sensibles | CooperativaDB, 1 (`LISTO`) |
| `PAR-CANCELAR` existe y está bien configurada; `PAR-EDITAR` no quedó congelada | SeguridadDB, 3 |
| `PAR_VALOR_CANCELADO` (y `PAR_VALOR_REGISTRADO`) existen y están activos | SeguridadDB, 4 |
| Solicitudes en curso sobre las banderas | SeguridadDB, 1 |
| Conservación de valores e historial | CooperativaDB, 6 (filas, estados y huella) y SeguridadDB, 5 (solicitudes por estado) |

## Despliegue

**Workflows de develop.** `develop_backend-dev.yml` y `develop_backend-dev2.yml` despliegan
el backend en `backend-dev` y `backend-dev2` en cada push a `develop` que toque
`Backend/**`, también al integrar un pull request. No aplican migraciones ni esperan una
aprobación. `main_backend.yml` hace lo mismo en producción con cada push a `main`.
`ensayo-migraciones.yml` solo ensaya en una copia y está apagado por variable. Por eso las
migraciones deben estar aplicadas y verificadas **antes** de integrar el pull request.

**Las migraciones son compatibles con el backend actual.** El backend de develop ya envía a
`PAR-EDITAR` toda programación de una clave sensible. Las claves y la operación nuevas no
le afectan. Mientras el backend nuevo no esté desplegado, un ADMIN aún podría cancelar
directamente un valor futuro de una bandera: la ventana entre migrar e integrar debe ser
corta, y el verificador muestra cualquier cambio.

**Orden seguro (sin modificar workflows):**

1. Mantener el pull request de D10 en borrador hasta el paso 6.
2. En Azure, solo lectura: `d10_banderas_sensibles.sql` (resultado 2 vacío) y
   `d10_solicitudes_en_curso.sql`. Guardar los resultados 6 y 5.
3. D3 en SeguridadDB; D1 y D2 en CooperativaDB (SSMS, con
   `SESSION_CONTEXT(N'migration_database')`).
4. Repetir los verificadores:
   - las seis banderas en `LISTO`;
   - `PAR-CANCELAR` y los eventos en `LISTO`;
   - sin solicitudes en curso;
   - los resultados de conservación iguales a los del paso 2, salvo la fila inicial de
     `FUNCION_CAJA_TRANSFERENCIA`.
5. Decidir si `FUNCION_CAJA_TRANSFERENCIA` debe estar encendida en alguna agencia. Con D10,
   las transferencias en ventanilla quedan apagadas hasta una solicitud `PAR-EDITAR`
   aprobada.
6. Integrar el pull request. El workflow despliega en `backend-dev` y `backend-dev2`.
7. Después del despliegue, repetir los verificadores y probar el `DELETE` de un valor
   sensible futuro: `202`.
8. Para producción, aplicar y verificar D1, D2 y D3 en sus bases antes de integrar
   `develop` en `main`.

Si las migraciones faltaran al desplegar, el backend no abre ninguna vía sin aprobación:
- sin D2 rechaza toda transferencia en ventanilla (`404`);
- sin D3 el `DELETE` de un valor sensible responde `503 OPERACION_NO_CONFIGURADA`;
- sin D1 las banderas siguen como antes de D10.

Opcional, solo con autorización: un paso previo al despliegue que ejecute los verificadores
de solo lectura y detenga el workflow si algo no está en `LISTO`, o un entorno de GitHub
con aprobación manual.

## Pruebas

- **Unitarias:**
  - `test_d10_banderas.py`;
  - `test_d10_par_cancelar.py`;
  - `test_d10_seguridad_ejecucion.py`;
  - `test_caj09.py` (función apagada con catálogo incompleto);
  - CAJ13 y CAJ15 a CAJ18, repetidas con todas las banderas apagadas (`tests/d10_apagadas.py`).
- **SQL local** (`E7_D10_SQL_LOCAL=1`), sobre copias desechables:
  - `test_d10_sql_local.py`: migraciones D1 y D2, scripts y los seis casos de `PAR-EDITAR`;
  - `test_d10_par_cancelar_sql_local.py`: los seis casos de autorización, la cadena de
    vigencias, la exclusión y la concurrencia, el cambio de fecha y de versión, el rechazo,
    la recuperación, la ruta `DELETE`, la migración D3 con los verificadores, la reversión de
    D1 con congelamiento y constancia, y la defensa por versión ante una constancia falsa;
  - `test_d10_colacion_sql_local.py`: los scripts con `Clave` en CI_AS y en BIN2, y E7-02 y
    E7-05. La carga inicial no sustituye ni reemplaza valores (tampoco cancelados), no
    programa para hoy ni admite banderas, no toca filas existentes, deja el evento con el
    acta y las dos personas, y es segura ante dos cargas simultáneas y frente a una
    aplicación E0-08 en curso.
- **E7-08 y E7-10:** las pruebas SQL del reverso diferido encienden
  `FUNCION_TRANSACCION_REVERSO` en su copia desechable. La de E7-08 sobre el laboratorio
  compartido no lo modifica: registra la comprobación y exige que haya ocurrido.
- **E7-11** (`E711_SQL_LOCAL=1`, `E711_HTTP_SQL_LOCAL=1`): la bandera se configura con la
  migración D2. `E711_HTTP_BASE` permite apuntar a una copia desechable.

Guía para el frontend: [D10-guia-frontend.md](D10-guia-frontend.md).
