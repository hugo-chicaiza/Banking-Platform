# E7-01 · E7-03 · E7-04 — Inventario de migraciones para Azure

Inventario para aplicar en Azure de forma controlada. **Nada de esto se ha ejecutado en Azure.**
Estado de Azure leído el 2026-12-01 en solo lectura con `scripts/sql/verificacion/e7_esquema_ventanilla.sql`.

## 1. Reglas comunes

- Todas las migraciones pendientes exigen `SESSION_CONTEXT('migration_database') = DB_NAME()`
  (lo fija el ejecutor E0-01; a mano: `EXEC sys.sp_set_session_context N'migration_database', N'<base>'`).
  Sin esa confirmación abortan antes de tocar nada.
- Todas son **idempotentes**: una segunda ejecución no cambia nada (ensayado dos veces seguidas).
- **Reversión** (`.down.sql`): solo fuera de producción y **solo antes de usar la funcionalidad**.
  Si la estructura ya tiene datos de operación, la reversión **se niega** (no borra evidencia):
  comprobantes, contadores, claves de idempotencia, rechazos, personas, comisiones y aprobaciones.
  Las de configuración o código (catálogo por canal, metadatos, parámetros, SP) sí revierten.
- Ensayo completo (2026-12-01) sobre una copia desechable del laboratorio
  (`CooperativaDB_E7_Ensayo_Lab`): reversión en orden inverso (se negó donde había datos, revirtió
  lo demás), reaplicación ×2 sin errores, verificación final completa. La copia se eliminó.
- El conjunto combinado con `origin/develop` pasa el validador del ejecutor (sin sellos repetidos).

## 2. CooperativaDB (en este orden)

| # | Migración | Qué hace | Depende de | Estado Azure | Reversión | Autorización |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | `202612030900_e111_limites_operacion` | Solo `Parametros.LimiteOperacion` (restricciones, unicidad por alcance, índice que cubre al autorizador) | Tipo, canal y agencia | Falta (confirmado: la tabla no existe) | Se niega si hay límites | **Rama E1-11**, no E7; con sqlcmd/SSMS, no con el ejecutor. Opcional para E7: sin la tabla, el SP omite la capa institucional |
| 1 | `202612010900_e7401_reintento_ventanilla` | Huella y resultado de idempotencia | `Transaccion` | **Aplicada** | Se niega con datos | — (ya aplicada) |
| 2 | `202612011000_e7401_secuencia_comprobante` | Contador de comprobante por agencia y canal | — | **Aplicada** | Se niega si se usó | — (ya aplicada; sin guarda de destino, no se edita) |
| 3 | `202612011200_e7401_secuencia_diaria` | Contador diario de secuencial/STAN | — | Falta | Se niega con datos | — |
| 4 | `202612011300_e7401_idempotencia_operacion` | `Transaccion.ClaveIdempotencia varchar(64)`, única por (IdCanal, clave) | 1 | Falta | Se niega con claves | — |
| 5 | `202612011400_e7401_operaciones_canal` | `TipoTransaccionCanal`, canal `SIS`, filas VENT/ATM | `TipoTransaccion`, `Canal` | Falta | Revierte (configuración) | Códigos `210000`/`010000` del issue #401: confirmar |
| 6 | `202612011450_e705_trazabilidad_comision` | Exoneración y cobro en `TransaccionComision` | `ExoneracionComision` (E1-12, existe) | Falta | Se niega con datos | — |
| 7 | `202612011500_e705_autorizacion_comision` | `@ComisionAplicada` en `usp_AutorizarOperacion` | SP vigente | Falta | Restaura el SP | **SP compartido** |
| 8 | `202612011600_e7401_rechazo_sin_cuenta` | Rechazos de cuentas inexistentes | `Agencia`, `JornadasCaja`, `CodigosRespuesta` | Falta | Se niega con datos | — |
| 9 | `202612021000_e706_transaccion_solicitud` | `Transaccion.IdSolicitud` único (E0-08) | — | Falta | Se niega con datos | — |
| 10 | `202612021100_e7401_metadatos_operacion` | Prefijo de comprobante (siembra `VEN`), `EsReversible`, `RequierePresencia`, `MotivoReverso` | 5 | Falta | Revierte; se niega si hay `MotivoReverso` | — |
| 11 | `202612021200_e703_transaccion_persona` | Persona presente; define `CAJ_MONTO_ORIGEN_FONDOS` **sin valor** | `Cliente`, `Parametros` | Falta | Se niega con datos | — |
| 12 | `202612021300_e7_parametros_caja` | `FUNCION_CAJA_*` **apagadas**; `CAJ_SERIES_DENOMINACIONES` sin valor | `Parametros` | Falta | Revierte si siguen apagadas | — |
| 13 | `202612021400_e7401_autorizador_capas` | SP: tres capas por fecha contable, cliente presente, SIS sin cupos | 5 y 7 (verifica ambas) | Falta | Restaura la versión de 7 | **SP compartido**; autorizado solo en laboratorio |

## 3. SeguridadDB (en este orden)

| # | Migración | Qué hace | Depende de | Reversión |
| --- | --- | --- | --- | --- |
| 0 | `202612030900_e111_limite_evento` | Solo `PAR_LIMITE_REGISTRADO` (`PAR_FERIADO_EDITADO` ya está en develop, #619) | `Auditoria.TipoEvento` | Conserva el tipo si ya se usó (**rama E1-11**) |
| 1 | `202612011100_e7401_evento_rechazo` | Evento `TRX_RECHAZADA` | `Auditoria.TipoEvento` | Borra el evento |
| 2 | `202612021005_e706_aprobacion_monetaria` | Operación E0-08 `CAJA-MONETARIA` | `Seguridad.TransaccionesInterfaz` | No borra si ya hay solicitudes |
| 3 | `202612021010_e7401_evento_operacion` | Evento `TRX_OPERACION` (procesos SIS) | `Auditoria.TipoEvento` | Borra el evento |

`202612021005` se renombró desde `202612021000` (sello que ocupa #618). Los eventos
`REGISTRAR_DEPOSITO` y `REGISTRAR_RETIRO` ya existen en Azure.

## 4. Procedimiento sugerido

1. **Antes:** respaldo (E0-02) y `scripts/sql/verificacion/e7_esquema_ventanilla.sql` en ambas bases
   (solo lectura). Guardar el resultado.
2. **Autorizaciones:** confirmar por escrito 7 y 13 (SP compartido) y los códigos de procesamiento
   de 5. La migración 0 (límites de E1-11) llega por el PR de E1-11; puede ir antes o después: el
   autorizador la usa si existe y la omite si no.
3. **Aplicar** con el ejecutor E0-01 (`MIGRACIONES_HABILITADAS=true`, login administrativo), primero
   SeguridadDB y luego CooperativaDB, en el orden de las tablas. Si el ejecutor aún no está activo,
   aplicar a mano archivo por archivo fijando antes el contexto de destino.
4. **Después:** repetir la verificación; todas las filas deben quedar en 1 y sin columnas
   preliminares. Comprobar en el SP la marca `E7401_AUTORIZADOR_CAPAS`.
5. **Configuración institucional:** `scripts/sql/e7/configurar_azure_e7.sql` con las decisiones
   (umbral, código de procesamiento del cobro SIS, banderas, series opcional). Aborta si falta alguna.
6. **App Service:** `CAJA_DEPOSITO_*`, `CAJA_RETIRO_*` (el script lista los Id de canal y
   procesamiento); `E111_GRUPOS_WORKOS` lo documenta y valida E1-11.
7. **Reversión:** solo si aún no hay operaciones; en orden inverso. Con datos, las reversiones se
   niegan y la corrección debe ser una migración nueva.

## 5. Dependencia del código con las migraciones

El núcleo E7 envía `@ComisionAplicada` (7) y las capas (13) al SP: desplegar el código sin esas
migraciones hace fallar cada autorización. Desplegar primero las migraciones (con las banderas
apagadas no hay operaciones) y luego el código.

## 6. E1-11: límites separados de feriados (2026-12-01)

- La migración mixta `202611301630_parametros_e111` se **retiró** de la rama E7 y de la rama
  `feat/backend-e111-operational-parameters`: traía cambios de feriados (`Feriado.Anulado`,
  `EsExtraordinario`, `CoberturaFeriado`) que develop no usa. Los feriados vigentes son los de
  #619/#620, sin migración de CooperativaDB y con `PAR_FERIADO_EDITADO` en
  `202612021100_parametros_feriado_evento`.
- En la rama de E1-11 la sustituyen `202612030900_e111_limites_operacion` (CooperativaDB) y
  `202612030900_e111_limite_evento` (SeguridadDB). Mismo esquema que el original más:
  `CK_LimiteOperacion_AlgunMonto` (el servicio ya lo exige), `CK_LimiteOperacion_Grupo`
  (`GrupoID > 0`), `UX_LimiteOperacion_Alcance` (único por tipo, canal, grupo, agencia y desde,
  solo activos; el servicio ya impide solapes) e `IX_LimiteOperacion_Vigente` (filtrado a activos,
  incluye montos y vigencia). En una base existente solo agrega lo que falta.
- Ajustes finales de las dos migraciones E1-11 (2026-12-02): una sola transacción atómica; destino
  explícito `CooperativaDB` o `SeguridadDB` (o un laboratorio local autorizado con
  `migration_lab_database`); rechazo si hay una transacción previa (57719). Por esto último **no se
  aplican con el ejecutor E0-01** (siempre abre una transacción): se aplican con sqlcmd o SSMS.
- Compatibilidad con el autorizador E7 (202612021400): misma condición de vigencia
  (`VigenciaDesde <= día`, `VigenciaHasta` nula o posterior), `Estado = 'A'`, la misma precedencia
  (agencia > grupo > global, luego desde e Id) y el SP usa `IX_LimiteOperacion_Vigente`
  (52 búsquedas en la suite E7, 0 en el índice antiguo). Suite SQL de E7: 11/11 con la migración
  aplicada. Con varios grupos por usuario, el SP y `limite_institucional` eligen la misma fila en 10
  casos (`test_autorizador_sql_local.py`): con la misma especificidad gana `VigenciaDesde`, luego
  el `IdLimiteOperacion` mayor, sin importar el orden de los grupos.
- Ensayo en una copia desechable sin la tabla (como Azure): creación, idempotencia, rechazo de
  duplicado por alcance, de montos vacíos, de `GrupoID = 0`, de umbral mayor que el máximo y de
  vigencia invertida; reversión negada con datos y permitida vacía.
- La rama E1-11 se actualizó sobre `origin/develop` (fusión local **sin commit**): conserva los
  feriados de #619/#620 sin cambios y retira la implementación anterior de feriados y sus pruebas
  obsoletas; quedan solo los límites (rutas, permisos, auditoría y las migraciones `202612030900`).
  Pruebas E1-11: unitarias 6284 pasan (1 omitida), SQL `test_e111_sql.py` 4/4.
- **`E111_GRUPOS_WORKOS` es propiedad de E1-11** (`settings.e111_grupos_workos` y
  `parametros.limites.grupos_autorizados`). E7 ya no declara el ajuste: `nucleo.grupos_limite`
  consume `grupos_autorizados` y, si E1-11 aún no está integrado, devuelve `()` (sin grupos, la capa
  institucional solo aplica límites globales o de agencia, y sin la tabla no aplica). **Orden de
  integración:** E1-11 antes que E7; en otro orden E7 funciona, pero sin límites por grupo.
