# E7-01 · E7-03 · E7-04 — Inventario de migraciones para Azure

Inventario para aplicar en Azure de forma controlada. En Azure solo están aplicadas las E7 1 y 2 y
las dos de E1-11 (#621, ya en develop); **las demás de E7 están pendientes**. Estado de Azure leído
el 2026-12-01 en solo lectura con `scripts/sql/verificacion/e7_esquema_ventanilla.sql`; la
aplicación de E1-11 la confirmó el equipo el 2026-12-02.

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
| 0 | `202612030900_e111_limites_operacion` | Solo `Parametros.LimiteOperacion` (restricciones, unicidad por alcance, índice que cubre al autorizador) | Tipo, canal y agencia | **Aplicada** (E1-11, #621) | Se niega si hay límites | — (de develop; E7 no la incluye ni la modifica) |
| 1 | `202612010900_e7401_reintento_ventanilla` | Huella y resultado de idempotencia | `Transaccion` | **Aplicada** | Se niega con datos | — (ya aplicada) |
| 2 | `202612011000_e7401_secuencia_comprobante` | Contador de comprobante por agencia y canal | — | **Aplicada** | Se niega si se usó | — (ya aplicada; sin guarda de destino, no se edita) |
| 3 | `202612011200_e7401_secuencia_diaria` | Contador diario de secuencial/STAN | — | Falta | Se niega con datos | — |
| 4 | `202612011300_e7401_idempotencia_operacion` | `Transaccion.ClaveIdempotencia varchar(64)`, única por (IdCanal, clave) | 1 | Falta | Se niega con claves | — |
| 5 | `202612011400_e7401_operaciones_canal` | `TipoTransaccionCanal` (`CodigoProcesamiento varchar(6)` de seis dígitos), canal `SIS`, filas VENT/ATM | `TipoTransaccion`, `Canal` | Falta | Revierte (configuración) | Códigos `210000`/`010000` del issue #401: confirmar |
| 6 | `202612011450_e705_trazabilidad_comision` | Exoneración y cobro en `TransaccionComision` | `ExoneracionComision` (E1-12, existe) | Falta | Se niega con datos | — |
| 7 | `202612011500_e705_autorizacion_comision` | `@ComisionAplicada` en `usp_AutorizarOperacion` | SP vigente | Falta | Restaura el SP | **SP compartido** |
| 8 | `202612011600_e7401_rechazo_sin_cuenta` | Rechazos de cuentas inexistentes | `Agencia`, `JornadasCaja`, `CodigosRespuesta` | Falta | Se niega con datos | — |
| 9 | `202612021000_e706_transaccion_solicitud` | `Transaccion.IdSolicitud` único (E0-08) | — | Falta | Se niega con datos | — |
| 10 | `202612021100_e7401_metadatos_operacion` | Prefijo de comprobante `varchar(3)` de tres letras (siembra `VEN`), `EsReversible`, `RequierePresencia`, `MotivoReverso` | 5 | Falta | Revierte; se niega si hay `MotivoReverso` | — |
| 11 | `202612021200_e703_transaccion_persona` | Persona presente; define `CAJ_MONTO_ORIGEN_FONDOS` **sin valor** | `Cliente`, `Parametros` | Falta | Se niega con datos | — |
| 12 | `202612021300_e7_parametros_caja` | `FUNCION_CAJA_*` **apagadas**; `CAJ_SERIES_DENOMINACIONES` sin valor | `Parametros` | Falta | Revierte si siguen apagadas | — |
| 13 | `202612021400_e7401_autorizador_capas` | SP: tres capas por fecha contable, cliente presente, SIS sin cupos | 5 y 7 (verifica ambas) | Falta | Restaura la versión de 7 | **SP compartido**; autorizado solo en laboratorio |

## 3. SeguridadDB (en este orden)

| # | Migración | Qué hace | Depende de | Reversión |
| --- | --- | --- | --- | --- |
| 0 | `202612030900_e111_limite_evento` | Solo `PAR_LIMITE_REGISTRADO` (`PAR_FERIADO_EDITADO` ya está en develop, #619) | `Auditoria.TipoEvento` | **Aplicada** (E1-11, #621; de develop, E7 no la modifica) |
| 1 | `202612011100_e7401_evento_rechazo` | Evento `TRX_RECHAZADA` | `Auditoria.TipoEvento` | Borra el evento |
| 2 | `202612021005_e706_aprobacion_monetaria` | Operación E0-08 `CAJA-MONETARIA` | `Seguridad.TransaccionesInterfaz` | No borra si ya hay solicitudes |
| 3 | `202612021010_e7401_evento_operacion` | Evento `TRX_OPERACION` (procesos SIS) | `Auditoria.TipoEvento` | Borra el evento |

`202612021005` se renombró desde `202612021000` (sello que ocupa #618). Los eventos
`REGISTRAR_DEPOSITO` y `REGISTRAR_RETIRO` ya existen en Azure.

## 4. Procedimiento sugerido

1. **Antes:** respaldo (E0-02) y `scripts/sql/verificacion/e7_esquema_ventanilla.sql` en ambas bases
   (solo lectura). Guardar el resultado.
2. **Autorizaciones:** confirmar por escrito 7 y 13 (SP compartido) y los códigos de procesamiento
   de 5. Las migraciones 0 (E1-11) ya están aplicadas: el autorizador aplicará la capa
   institucional en cuanto exista la 13.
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

## 6. E1-11 integrado (#621, 2026-12-02)

- E1-11 llegó a develop con `202612030900_e111_limites_operacion` y `202612030900_e111_limite_evento`,
  ya aplicadas en Azure. La rama E7 se actualizó sobre ese develop: **no duplica** sus migraciones,
  rutas ni ajustes. Se retiró la copia mixta `202611301630_parametros_e111` y el ajuste
  `e111_grupos_workos` propio de E7.
- **`E111_GRUPOS_WORKOS` es propiedad de E1-11** (`settings.e111_grupos_workos`,
  `parametros.limites.grupos_autorizados`); `nucleo.grupos_limite` la importa directamente.
- Compatibilidad con el autorizador E7 (13): misma vigencia (`VigenciaDesde <= día`,
  `VigenciaHasta` nula o posterior), `Estado = 'A'` y la misma precedencia que
  `cuentas.repository.limite_institucional` (agencia > grupo > global; luego `VigenciaDesde` y el
  `IdLimiteOperacion` mayor, sin importar el orden de los grupos). Una prueba SQL lo compara en 10
  casos (`test_autorizador_sql_local.py`); el SP usa `IX_LimiteOperacion_Vigente`.
- Las migraciones de E1-11 rechazan una transacción previa y por eso no se aplican con el ejecutor
  E0-01 (siempre abre una). Las de E7 no tienen esa guarda: siguen siendo aplicables con el ejecutor.
