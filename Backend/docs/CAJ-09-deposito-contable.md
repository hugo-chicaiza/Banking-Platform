# Depósito contable de ventanilla

CAJ-09 requiere la bandera institucional `FUNCION_CAJA_DEPOSITO`. No usa
variables de entorno: todo sale de los catálogos, después de comprobar la
bandera (con la función apagada responde 404 sin leer el catálogo).

| Dato | Origen |
| --- | --- |
| Canal | `Canal.Canal` activo con código `VENT` |
| País de origen | Agencia de la jornada → `Catalogo.Ciudad` → `Catalogo.Paises` (activo) |
| Procesamiento, movimiento de caja, prefijo y plantilla | `Transacciones.TipoTransaccionCanal` (VENT, `Deposito`) |

Si falta alguno, la operación responde 503 `CONFIGURACION_INCOMPLETA` y no
mueve dinero. El código institucional de ingreso para CAJ-09 es `DEPOSITO`.
El repositorio lo resuelve por código, estado activo y naturaleza de ingreso.
Las operaciones rechazadas se numeran con la misma fila del catálogo que las
exitosas (sin exigir `Permitido`, porque pueden rechazarse justamente por
eso), así que comparten prefijo y código de procesamiento.
Instalar la migración `202612011000_e7401_secuencia_comprobante` para emitir
comprobantes `VEN-<agencia>-<consecutivo de siete dígitos>`. El contador
por agencia y canal se inicializa al reservar el primer número, usando el
mayor comprobante histórico del mismo formato y prefijo. Los comprobantes
históricos de formato fechado conservan su numeración. STAN y RRN
conservan el consecutivo diario y su bloqueo transaccional.

El flujo usa el reloj SQL, el subproducto vigente de la cuenta y la
plantilla `CAJA_DEPOSITO`. Resuelve CAPITAL con la fecha contable y
vincula el asiento a la transacción y al movimiento de caja. Cuando la
autorización devuelve una comisión positiva, responde
`COMISION_DEPOSITO_NO_DISPONIBLE` y revierte la operación.

Ejemplo de reintento: repetir el POST con el mismo `registroUnico`, jornada
y cuerpo. El servidor devuelve el comprobante con HTTP 200 y
`Idempotent-Replay: true`. La creación responde HTTP 201.

Instalar la migración `202612010900_e7401_reintento_ventanilla` antes de
habilitar CAJ-09. Para depósitos nuevos se guarda la huella del cuerpo
validado y el comprobante inicial en la misma transacción. Una clave ya
usada con cambios en el cuerpo devuelve HTTP 409. Los registros previos
sin huella conservan la comparación disponible de tipo, cuenta, monto,
jornada, cajero y agencia.

Cuando el procedimiento de autorización devuelve un código de rechazo, el
backend revierte el intento original y registra la transacción `Rechazada`
con ese código y el evento `TRX_RECHAZADA` en un commit independiente. El
registro conserva la respuesta de error para reintentos con la misma huella.
Las validaciones previas a la autorización y los fallos técnicos conservan
sus respuestas actuales.
La migración `202612011100_e7401_evento_rechazo` registra el evento en
el catálogo de auditoría de SeguridadDB.

## Validación con exportaciones institucionales

`Backend/scripts/sql/reconstruir_e7_exportaciones.ps1` crea dos bases
nuevas en SQL Server local a partir del DDL exportado. Conserva los
laboratorios anteriores y omite las identidades externas y la
configuración específica de Azure.

Cargar `Backend/tests/sql/e7_caj09_semilla_local.sql` en la base nueva.
Con `E7_CAJ09_EXPORTACION_SQL=1`, la prueba
`test_caj09_exportacion_sql_local.py` usa la ruta HTTP y el motor SQL
restaurado con una sesión ficticia. Verifica el mínimo de apertura, la
activación, el rollback sin plantilla y los reintentos concurrentes. Cada
ejecución crea una cuenta ficticia distinta y conserva el resultado para
su inspección local.

## Aprobaciones monetarias y consulta de rechazos

- Cooperativa requiere el catálogo E1-11 de `ab2996e0`, el comprobante de ejecución de E0-08 y la migración `202612021000_e706_transaccion_solicitud`.
- Seguridad requiere el catálogo y la cola E0-08, y la migración `202612021005_e706_aprobacion_monetaria` (renombrada desde `202612021000`, sello que ocupa el cierre diario de #618). La decisión exige el permiso efectivo `caja:aprobar-monetaria` y el alcance de la agencia.
- `E111_GRUPOS_WORKOS` vincula roles efectivos con los identificadores de grupo del catálogo de límites. La revalidación usa los roles vigentes al ejecutar.
- El solicitante consulta `GET /api/v1/caja/solicitudes/{idSolicitud}` y recupera el comprobante reenviando la misma petición cuando la solicitud queda ejecutada. E0-08 conserva el rechazo y la cancelación de la solicitud.
- TRX-01 incluye los rechazos sin cuenta con `idRechazoSinCuenta` y `cuentaSolicitada`. El registro conserva su propio identificador y queda fuera de las tablas de movimientos.
