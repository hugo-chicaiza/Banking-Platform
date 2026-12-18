# E7-10 · Aporte a certificados y pago de su redención en ventanilla (#406)

## Alta del catálogo comercial de aportaciones

1. En CooperativaDB de `backend-dev2`, ejecutar primero `scripts/sql/verificacion/d9_clasificacion_aportacion_lectura.sql`. Cotejar el servidor con Azure Portal, verificar las claves confiables `SubProducto → Producto` y `Producto → TipoProducto`, y revisar el catálogo, las dependencias SQL y los disparadores. Se requiere cero pares incoherentes de cuenta/modelo, cero productos en `REVISAR` y un tipo activo `CERTIFICADO_APORTACION`. Corregir la deriva con el responsable del dato antes de aplicar el script. El diagnóstico no modifica el catálogo.
2. Confirmar que `202612171300_d9_tipo_cuenta_aportacion.up.sql` ya está aplicada. En la misma sesión de SSMS, fijar `migration_database` a la base `CooperativaDB` confirmada y ejecutar `scripts/sql/configurar_grupo_aportaciones.sql`. Usa el catálogo de grupos existente y permite repetir la operación. Crea o reutiliza `APO` (Aportaciones, naturaleza técnica `Cuenta`) y reasigna los certificados existentes de `CTA` o sin grupo conservando sus identificadores. Si detecta un grupo incompatible o vínculos activos de comisiones o seguros restringidos a otro grupo, revierte la configuración para que se revise el caso institucional. El script solo escribe el grupo y la pertenencia comercial del producto.
3. En **Organización → Productos → Aportaciones**, localizar `APO001`. Crearlo solo si todavía falta. El frontend usa el código de grupo `APO` devuelto por `GET /api/v1/productos/grupos` para mostrar la pestaña independiente y restringir su selector al `CERTIFICADO_APORTACION` de `GET /api/v1/productos/tipos?idGrupoProducto={idGrupoProducto}`. Usar el mismo filtro con el identificador de CTA para Cuentas. Sin filtro se conserva el cat?logo completo. Un grupo inexistente o inactivo devuelve 422 con `GRUPO_NO_EXISTE`. Agrupar los productos por `idGrupoProducto` y mantener los modelos bajo su producto. En `POST /api/v1/productos` enviar el `idGrupoProducto` de `APO`, `codigoProducto` con valor `APO001`, `nombreProducto`, `tipoProducto` con valor `Cuenta` e `idTipoProducto` del certificado. Omitir `tipoCuenta` al enviar el alta. Sigue siendo `NULL` en SQL y se deriva en las respuestas con `codigoTipoProducto`. El alta usa el monto mínimo y las operaciones presenciales ratificados.
4. Verificar el modelo `APO001-STD`. Si falta, crearlo por `POST /api/v1/productos/{idProducto}/subproductos`, con `codigoSubProducto`, `nombreSubProducto` y las condiciones institucionales. Si corresponde configurar cupos, usar `PUT /api/v1/productos/subproductos/{idSubProducto}/cupos` con `vigenciaDesde` y una entrada `cupos` con `idCanal`, `cupoDiarioMaximo`, `cupoMensualMaximo`, `montoMaxTransaccion` y `maxTransaccionesDia`. Un ADMIN con `prd-condicion` prepara `PRD-CONDICION`. Una segunda persona aprueba por E0-08 con `productos:aprobar`. Consultar los cupos vigentes y, cuando corresponda, solicitar `estado:"Activo"` por el flujo `PRD-ESTADO` de producto y modelo.
5. Verificar la resolución de `CAPITAL` sobre el modelo, las plantillas y los requisitos de activación. Conciliar el tope del API de certificados contra el mayor, la asignación efectiva y el 5 % vigente. Si la fuente oficial para la fecha devuelve 500 000 y el porcentaje es 5 %, el tope bruto esperado es 25 000, antes de descontar los aportes ya mantenidos por el titular. Mantener apagadas `FUNCION_CAJA_APORTE` y `FUNCION_CAJA_PAGO_REDENCION` durante la certificación. La redención conserva su tope anual y exige diciembre cerrado del ejercicio anterior cuando aplica ese control. No crear saldos, asientos de apertura ni cierres para habilitar este catálogo.

Estado: implementado y probado en local, **sin habilitar**. Las dos banderas se crean
apagadas y las filas VENT, con `Permitido=0`. Activarlo depende de la aprobación contable
(E4-03), de los códigos de procesamiento y de la configuración institucional que se
listan al final.

## Contrato

| Ruta | Rol | Respuestas |
|---|---|---|
| `POST /api/v1/caja/jornadas/{idJornada}/aportes` (`CAJAporteCertificado`) | CAJERO | `201` comprobante · `202` segunda aprobación E0-08 · `200` repetición (`Idempotent-Replay`) |
| `POST /api/v1/caja/jornadas/{idJornada}/retiros` con `idRedencion` (`CAJ11`) | CAJERO | Igual que el retiro: `201` · `202` · `200` |
| `POST /api/v1/caja/jornadas/{idJornada}/operaciones/prevalidacion` con `tipo: "Aporte_Certificado"` (`CAJ09Prevalidacion`) | CAJERO | `200` comisión, autorización, activación y `denominacionesConSerie`, sin registrar nada |
| `GET /api/v1/caja/cuentas/{idCuenta}/certificados` (`CAJCertificadosConsulta`) | CAJERO | `200` `{estado, minimoPrimerAporte, montoAdicionalPermitido, redencionPorPagar: {idRedencion, montoAutorizado} \| null}`, `Cache-Control: no-store` |

- **Aporte:** el cuerpo es el del depósito (`DepositoVentanilla`): `idCuenta`, `monto`,
  `registroUnico`, `desglose`, `depositante`, `declaracionOrigenFondos` y `piezas` (series
  de CAJ-10).
- **Prevalidación del aporte:** el mismo cuerpo sin `registroUnico` ni `piezas`, con
  `tipo: "Aporte_Certificado"`. Aplica las validaciones del envío (incluidos el mínimo del
  primer aporte y el tope de E6-09) e informa `denominacionesConSerie`.
- **Pago de redención:** es el retiro con `idRedencion`, con el presentante y el documento
  verificado igual que cualquier retiro. El monto debe ser el autorizado. Sin `idRedencion`
  el retiro funciona igual que antes. La transferencia no acepta `idRedencion`, y el campo
  no aparece en su esquema.
- **Consulta:** es la forma en que el cajero ve el tope disponible (lo pide la pantalla de
  aporte) y la redención por pagar. Reutiliza `aportes.resumen` y
  `aportes_repository.redencion` de E6-09. No expone la liquidación, las deudas, la causa
  ni el saldo. El resumen completo de E6-09 sigue reservado a ASESOR, SUPERVISOR, ADMIN y
  CUMPLIMIENTO.

`contract/caja.json` incluye las tres rutas.

## Qué se reutiliza y qué es propio

- **E7-01 (núcleo):** idempotencia por `registroUnico`, orden de bloqueos, fecha contable
  única, `usp_AutorizarOperacion`, numeración, rechazos registrados en un commit propio
  (tras revertir la operación) y auditoría.
- **E7-03 y E7-04 (ventanilla):**
  - Jornada abierta y desglose.
  - Depositante y origen de fondos en el aporte.
  - Presentante titular o autorizado con documento verificado en el pago.
  - Límite y suficiencia del efectivo de la caja.
- **E7-06:** umbral de segunda persona con la cola `CAJA-MONETARIA`. La solicitud aprobada
  se aplica con el mismo adaptador (`aprobacion_monetaria.Monetaria.aplicar`).
- **E6-09 (#669), sin cambios:**
  - `aportes.preparar_aporte`: cuenta APO001-STD de la agencia, bloqueo del titular, tope
    individual según el saldo contable de `CAPITAL`, activación con el primer aporte que
    alcanza el mínimo y auditoría `APO_APORTE_RECHAZADO_TOPE`.
  - `aportes.preparar_pago`: redención aprobada, asamblea si es retiro voluntario, deudas,
    tope anual y monto autorizado, bajo el bloqueo del año y del titular.
  - `aportes.confirmar_pago`: verifica el movimiento y el asiento contabilizado y marca la
    redención pagada.
- **Propio de E7-10:**

| | Aporte | Pago de redención |
|---|---|---|
| Tipo (`TipoVentanilla`) | `Aporte_Certificado` | `Redencion_Certificado` |
| Adaptador | `caja/aportes.py` | `caja/redenciones.py` |
| Bandera | `FUNCION_CAJA_APORTE` | `FUNCION_CAJA_PAGO_REDENCION` |
| Evento (#406) | `CAJ_APORTE` | `CAJ_PAGO_REDENCION` |
| Familia contable | `APORTE_CERTIFICADO` | `APORTE_REDENCION_CAJA` |
| Movimiento de caja | `DEPOSITO` | `RETIRO` |
| Comprobante | "Aporte a certificados" | "Pago de redención de certificados" |

El pago confirma la redención en `registrar_efectivo`. Ese paso corre en la misma
transacción, después del movimiento de la cuenta, del asiento y del efectivo, que es lo
que exige `confirmar_pago`.

El núcleo rechaza cualquier operación sobre una cuenta de certificados con
`CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO`. Solo estos dos adaptadores omiten ese motivo
(`motivos_tolerados`), porque E6-09 valida la cuenta. El depósito, el retiro sin
`idRedencion` y la transferencia siguen rechazados.

## Criterios de aceptación

| # | Criterio | Evidencia (prueba SQL salvo indicación) |
|---|---|---|
| 1 | Aporte sobre el tope → 422 `TOPE_APORTES_EXCEDIDO` con el monto permitido | `bloqueos: ["Monto permitido: USD x.xx"]`; la operación queda Rechazada (05) sin movimientos. Con 40 disponibles, de dos aportes simultáneos de 30 solo uno entra |
| 2 | Retiro en certificados sin redención aprobada → rechazo | Sin `idRedencion`: `CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO`. Con `idRedencion` y sin redención: 409 `REDENCION_NO_APROBADA` |
| 3 | Redención aprobada pagada en ventanilla: sale el monto aprobado, se contabiliza y queda pagada | El pago sale por el monto autorizado; otro monto devuelve 422 `MONTO_REDENCION_DISTINTO` con el autorizado. Asiento Debe CAPITAL (3103) / Haber 11010510. `PagoRedencion` registrado y `MontoPagado` igual al neto. Dos cobros simultáneos con claves distintas: uno 201 y otro 409 `REDENCION_SIN_MONTO_AUTORIZADO` |

Otros comportamientos verificados en la prueba SQL:

**Aporte**
- El primer aporte bajo el mínimo devuelve 422 `MONTO_BAJO_APERTURA` y no activa la cuenta.
- El primero que alcanza el mínimo deja la cuenta Activa.
- Repetir el envío devuelve 200 con el mismo comprobante; la misma clave con otro monto
  devuelve 409.
- Asiento Debe 11010510 / Haber 3103, movimiento `DEPOSITO` y evento `CAJ_APORTE`.
- Sin plantilla vigente devuelve 409 y no queda nada.
- Con una redención aprobada, el aporte devuelve 409 `CUENTA_SIN_APORTES`.

**Pago de redención**
- `REDENCION_NO_COINCIDE` si `idRedencion` no es la redención aprobada.
- `PERSONA_NO_AUTORIZADA` si quien cobra no es titular ni autorizado.
- Con la bandera apagada devuelve 404 `FUNCION_NO_DISPONIBLE`.
- Movimiento `RETIRO` y evento `CAJ_PAGO_REDENCION`.

**Cuadre:** suma el aporte en `TotalDepositos` y el pago en `TotalRetiros`; el disparador
lo acepta (CUADRADO).

## Permisos

#406 menciona `CAJ-DEPOSITO` para el aporte y `CAJ-RETIRO` para el pago. Las rutas exigen
el rol CAJERO, igual que `POST .../depositos` y `POST .../retiros`. En el catálogo vigente
`caj-deposito` y `caj-retiro` no se exigen en esas rutas, así que exigirlos solo aquí
dejaría al aporte y al pago con una regla distinta. Si se decide exigirlos, debe hacerse
en las cuatro operaciones a la vez, junto con su asignación institucional.

## Límites heredados (sin modificar E6-09 ni el núcleo)

| Límite | Evidencia | Efecto en ventanilla |
|---|---|---|
| La cuenta debe ser de la agencia de la jornada | `aportes_repository.cuenta` filtra por agencia | 404 `CUENTA_NO_ENCONTRADA` en otra agencia |
| El aporte solo admite cuentas Activa o PendienteDeposito, con cliente Activo y sin redención | `validar_aporte` | Inactiva o Bloqueada: 409 `CUENTA_SIN_APORTES` (el depósito sí admite esos estados) |
| Capital social sin configuraci?n contable v?lida | `_tope` devuelve `None` | 409 `CAPITAL_SOCIAL_NO_DISPONIBLE`; la consulta devuelve `montoAdicionalPermitido: null` |
| Una cuenta que no es de certificados devuelve 404 | `repo.cuenta` | 404 `CUENTA_NO_ENCONTRADA` |
| E6-09 paga cuentas Activa o Inactiva; el núcleo solo debita Activa | `ESTADOS_ADMITIDOS["D"]` | Una cuenta Inactiva con redención no se paga en caja (409 `CUENTA_NO_ACTIVA`); se paga a ahorro (E6-09) o se reactiva antes |
| El cobro en caja exige titular o autorizado vigente | E7-04 `_puede_retirar` | Por fallecimiento, los herederos no cobran en caja; usar el abono a ahorro de E6-09 o la decisión institucional sobre herederos |
| La redención con deudas no se compensa | `preparar_pago` | 409 `COMPENSACION_NO_DISPONIBLE` |
| La restricción `SALDO_MINIMO` del subproducto se aplica a todo débito | `usp_AutorizarOperacion` | APO001-STD no debe tener saldo mínimo para VENT, o el pago total se rechaza |
| El monto que muestra la consulta proviene de `resumen` | `resumen` no descuenta lo ya pagado contra el tope anual | El pago lo recalcula bajo bloqueo; si difiere, el 422 trae el monto vigente |

## Reverso

Como pide #405, el aporte se reversa con E7-08 igual que un depósito, mediante una
solicitud E0-08 que aprueba otra persona:
- Se crea una transacción espejo `Aporte_Certificado` con MTI 0400 en la jornada del solicitante.
- Se invierte el asiento (3103 al debe, caja al haber) con la fecha del día y se devuelven sus comisiones.
- Se registra el egreso `REVERSO_DEPOSITO` con las piezas entregadas.
- Si era el primer aporte, la cuenta vuelve a `PendienteDeposito`.

El cuadre descuenta el espejo de los depósitos. No hace falta ninguna plantilla nueva.

Hay dos casos que no se reversan; ambos responden `409 REVERSO_NO_SOPORTADO`:
- **El pago de redención.** #405 excluye las redenciones, y revertirlo implicaría deshacer
  `PagoRedencion` en E6-09.
- **El aporte de una cuenta con liquidación aprobada.** E6-09 fija `MontoAportes` con el
  saldo de ese momento y, además, ya rechaza nuevos aportes en esa cuenta. Es un control
  interno de integridad financiera confirmado por negocio el 12-12-2026; la regla, su
  fundamento normativo y la evidencia de concurrencia están en
  [E7-10-control-reverso-aportes.md](E7-10-control-reverso-aportes.md).

El comprobante de reverso se imprime en `GET /transacciones/{id}/comprobante` usando el id
del espejo, con el mismo permiso y la misma auditoría que el original. Muestra el
comprobante reversado y la comisión devuelta.

## Cuadre de caja

`calcular_totales` y `Caja.trg_CuadreCaja_Totales` cuentan `Aporte_Certificado` como
depósito y `Redencion_Certificado` como retiro: ambos mueven efectivo de la caja. La
migración reemplaza solo esos dos fragmentos de la versión E7-09 del disparador y se
detiene si encuentra otra versión.

## Instalación (SSMS, con autorización)

1. CooperativaDB: `EXEC sys.sp_set_session_context N'migration_database', N'<base>'` y
   `migrations/cooperativa/202612111000_e710_aporte_ventanilla.up.sql`. Requiere E6-09
   (`202612081200_e609_aportes`). Crea las dos banderas en `'false'` y actualiza el disparador.
2. SeguridadDB: `migrations/seguridad/202612111001_e710_evento_aporte.up.sql` (eventos
   `CAJ_APORTE` y `CAJ_PAGO_REDENCION`).
3. Desplegar el backend.
4. Cuando Transacciones apruebe los códigos, ejecutar en CooperativaDB
   `EXEC sys.sp_set_session_context N'e710_procesamiento_aporte', N'<6 dígitos>'`, y lo
   mismo con `e710_procesamiento_redencion`, cada uno cuando exista. Luego ejecutar
   `scripts/sql/e7/configurar_e710_aportes.sql`. El script exige la plantilla aprobada de
   cada fila y crea las filas VENT con `Permitido=0`. Con D10 aplicada (bandera de la fila
   sensible y sin ningún `'true'` vigente ni programado), la fila queda `Permitido=1`:
   desde entonces la bandera, que solo cambia con aprobación independiente (PAR-EDITAR),
   es el único control (ver `docs/D10-banderas-sensibles.md`). El prefijo es el común de
   depósito y retiro (`VEN` en Dev), salvo que se indique `e710_prefijo`.
5. Verificar con `scripts/sql/verificacion/e710_cooperativa.sql` y `e710_seguridad.sql`.

Reversión, solo fuera de producción: los `down` se niegan si hay efectivo de aportes o
redenciones en caja, o evidencia de auditoría de los eventos.

## Requisitos de activación (bandera y `Permitido`, por tipo)

- Verificar las plantillas aprobadas en E4-03 (paquete AMPLIACION) y la cuenta hoja de
  `CAPITAL` que el segmento institucional resuelve para `CERTIFICADO_APORTACION`.
  - `APORTE_CERTIFICADO`: Debe FIJA 11010510 / Haber PRODUCTO CAPITAL.
  - `APORTE_REDENCION_CAJA`: Debe PRODUCTO CAPITAL / Haber FIJA 11010510.
    El paquete contable propone el concepto exclusivo `APORTE_REDENCION_CAJA`
    («Redención de aporte pagada en caja»). Si existe una versión aprobada que
    apunta al concepto compartido de ahorro, preparar una nueva versión en E4-03
    con `codigoPlantilla=APORTE_REDENCION_CAJA`, su `idConceptoContable` activo
    y tramitar su aprobación institucional. El cambio de
    concepto se aplica a los asientos de la nueva vigencia.
- Subproducto APO001-STD activo, con cupo VENT (`ProductoCanalCupo`), su clase CAPITAL y
  sin restricción `SALDO_MINIMO` que impida el pago total.
- Aporte: saldo de la cuenta configurada para `CAPITAL` en el balance de comprobación del
  último mes cerrado. Antes del primer cierre mensual se consulta el balance del mes en
  curso hasta la fecha de operación. Debe estar vigente `CTA_APORTE_TOPE_PORCENTAJE`.
- Pago: los parámetros de redención de E6-09 vigentes (tope anual y asamblea, si aplica).
- Códigos de procesamiento aprobados.
- Con todo lo anterior: `Permitido=1` y la bandera en `'true'` por agencia (E0-09). Con
  D10 la bandera es sensible: un ADMIN solicita el valor y lo aprueba otra persona con
  `parametros:aprobar` y alcance sobre la agencia.

## Pruebas

- Unitarias: `tests/unit/test_caja_aportes.py`, `tests/unit/test_caja_redenciones.py` y
  `tests/unit/test_e710_reversos.py`, más el inventario de rutas, el catálogo de eventos,
  TRX-03 (`test_trx03.py`) y el comprobante de reverso (`test_comprobantes.py`).
- SQL local: `tests/integration/test_e710_sql_local.py` con `E710_SQL_LOCAL=1`. Restaura una
  copia desechable de `CooperativaDB_E7_Actual_Lab`, aplica la migración dos veces, la
  revierte, ensaya el script de configuración y recorre los dos flujos HTTP completos; al
  final elimina la copia.
  - En la misma copia también se recorre el reverso del aporte:
    - solicitud y aprobación E0-08;
    - restauración de la apertura;
    - asiento espejo y egreso de caja con sus piezas;
    - rechazo de un segundo reverso, del pago de redención y del aporte liquidado;
    - cuadre e impresión del comprobante de reverso.
  - Las plantillas, el subproducto, la cuenta 3103 y la redención aprobada de la copia son
    datos ficticios de la prueba.
  - El tope se fija en la prueba, porque su cálculo desde el balance tiene su propia prueba
    en E6-09.

## Capital social antes del primer cierre mensual

El tope individual se calcula con el saldo institucional contabilizado hasta la fecha contable de la operaci?n. En una cooperativa reci?n constituida, el saldo es cero hasta contabilizar el capital de apertura. En una migraci?n, el mayor incluye el asiento de apertura y los asientos de reclasificaci?n de E2-01 que ya est?n contabilizados. El c?lculo lee movimientos del mismo mayor que utiliza el balance de comprobaci?n. Si el legado carece del asiento de apertura, Contabilidad debe conciliarlo y registrarlo por el procedimiento institucional antes de habilitar aportes.

La ficha institucional debe indicar el segmento. Contabilidad configura la clase CAPITAL de certificados conforme al CUC instalado para ese segmento y la asignaci?n vigente de APO001-STD. Se verifica que la asignaci?n sea un auxiliar imputable dentro de la cuenta base y que su grupo de cuatro d?gitos sea patrimonial y acreedor. La lectura al ?ltimo cierre sigue la asignaci?n vigente en ese cierre, de modo que una reclasificaci?n posterior dentro del mismo grupo no vuelve a sumar el capital. Despu?s del primer cierre mensual, el tope individual usa el ?ltimo mes cerrado anterior a la operaci?n. Para el tope anual de redenci?n se exige diciembre cerrado del ejercicio anterior.

## Verificaci?n local del grupo APO

Pasaron 142 pruebas unitarias de productos, certificados, aportes, redenciones y reversos. En una copia de SQL Server local pas? `test_tipo_cuenta_aportacion_preserva_catalogo_y_protege_reversion`, incluida la aplicaci?n repetida del script con una cuenta emitida y la comprobaci?n de su saldo. La configuraci?n comercial queda pendiente en los entornos desplegados.
