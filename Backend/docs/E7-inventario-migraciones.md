# E7-01 · E7-03 · E7-04 — Inventario de migraciones para Azure

Todas las migraciones E7 de este inventario se aplicaron manualmente en CooperativaDB y
SeguridadDB y su resultado se verificó en Azure, incluida la reconciliación de comprobantes.
El estado refleja la confirmación del equipo del 2026-12-02.

## 1. Reglas comunes

- Las migraciones E7 posteriores a la secuencia original exigen `SESSION_CONTEXT('migration_database') = DB_NAME()`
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

| # | Migración | Qué hace | Depende de | Estado Azure | Reversión | Nota |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | `202612030900_e111_limites_operacion` | Solo `Parametros.LimiteOperacion` (restricciones, unicidad por alcance, índice que cubre al autorizador) | Tipo, canal y agencia | **Aplicada** (E1-11, #621) | Se niega si hay límites | — (de develop; E7 no la incluye ni la modifica) |
| 1 | `202612010900_e7401_reintento_ventanilla` | Huella y resultado de idempotencia | `Transaccion` | **Aplicada y verificada** | Se niega con datos | — (ya aplicada) |
| 2 | `202612011000_e7401_secuencia_comprobante` | Contador de comprobante por agencia y canal | — | **Aplicada y verificada** | Se niega si se usó | DDL histórico y cambio para bases nuevas en §7 |
| 3 | `202612011200_e7401_secuencia_diaria` | Contador diario de secuencial/STAN | — | **Aplicada y verificada** | Se niega con datos | — |
| 4 | `202612011300_e7401_idempotencia_operacion` | `Transaccion.ClaveIdempotencia varchar(64)`, única por (IdCanal, clave) | 1 | **Aplicada y verificada** | Se niega con claves | — |
| 5 | `202612011400_e7401_operaciones_canal` | `TipoTransaccionCanal` (`CodigoProcesamiento varchar(6)` de seis dígitos), canal `SIS`, filas VENT/ATM | `TipoTransaccion`, `Canal` | **Aplicada y verificada** | Revierte (configuración) | Códigos `210000`/`010000` del issue #401 |
| 6 | `202612011450_e705_trazabilidad_comision` | Exoneración y cobro en `TransaccionComision` | `ExoneracionComision` (E1-12, existe) | **Aplicada y verificada** | Se niega con datos | — |
| 7 | `202612011500_e705_autorizacion_comision` | `@ComisionAplicada` en `usp_AutorizarOperacion` | SP vigente | **Aplicada y verificada** | Restaura el SP | **SP compartido** |
| 8 | `202612011600_e7401_rechazo_sin_cuenta` | Rechazos de cuentas inexistentes | `Agencia`, `JornadasCaja`, `CodigosRespuesta` | **Aplicada y verificada** | Se niega con datos | — |
| 9 | `202612021000_e706_transaccion_solicitud` | `Transaccion.IdSolicitud` único (E0-08) | — | **Aplicada y verificada** | Se niega con datos | — |
| 10 | `202612021100_e7401_metadatos_operacion` | Prefijo de comprobante `varchar(3)` de tres letras (siembra `VEN`), `EsReversible`, `RequierePresencia`, `MotivoReverso` | 5 | **Aplicada y verificada** | Revierte; se niega si hay `MotivoReverso` | — |
| 11 | `202612021200_e703_transaccion_persona` | Persona presente; define `CAJ_MONTO_ORIGEN_FONDOS` **sin valor** | `Cliente`, `Parametros` | **Aplicada y verificada** | Se niega con datos | — |
| 12 | `202612021300_e7_parametros_caja` | `FUNCION_CAJA_*` **apagadas**; `CAJ_SERIES_DENOMINACIONES` sin valor | `Parametros` | **Aplicada y verificada** | Revierte si siguen apagadas | — |
| 13 | `202612021400_e7401_autorizador_capas` | SP: tres capas por fecha contable, cliente presente, SIS sin cupos | 5 y 7 (verifica ambas) | **Aplicada y verificada** | Restaura la versión de 7 | **SP compartido** |
| 14 | `202612031000_e7401_secuencia_comprobante_varchar` | Reconciliación de 2: `IdAgencia` de `char(3)` a `varchar(3)` con la misma intercalación, PK y filas; `CK_SecuenciaComprobante_Agencia` (tres caracteres) | 2 | **Aplicada y verificada** | Sin reversión propia (documentada); E7 se retira con la reversión de 2 | — (ver §7) |
| 15 | `202612091800_caj10_series_parametrizadas` | `usp_RegistrarSeriesBilletes` sin billetes de 50 y 100 fijos: billete activo del catálogo y presente en `CAJ_SERIES_DENOMINACIONES` vigente (fecha de la operación y agencia de su jornada); series no superan el desglose de E7-08. Misma firma | 12 y `202612031630` (E7-08) | **Aplicada y verificada (2026-12-09)**: verificador 03 = APLICADA, igual al repositorio, firma OK, seis controles OK; SHA-256 sin CR instalado `F8E9BDF229A370E7C84CE06584FE3AF5F5CFB7503F30EEF9758677E4E2DBE32C`; `CAJ10_DefinicionAnterior` = `8002F5A23DE3C830766E4AF2CF094B4DAE3E285F9A6DBB40664BA745A9D5D624` (original de Azure) | Restaura exactamente la definición reemplazada (propiedad extendida `CAJ10_DefinicionAnterior`) y comprueba su SHA-256; no borra series | Solo reemplaza definiciones reconocidas por SHA-256 sin CR: `8002F5A2…` (Azure) o `3FD641B5…` (laboratorio: mismo texto con el nombre entre corchetes y salto de línea final); cualquier otra, 57712. Guardar antes la sección 12 de `verificacion/e703_bloqueos_ventanilla.sql` |
| 16 | `202612091900_e7401_textos_tipo_transaccion` | Texto sin "socio" (E7-01): `Desembolso_Credito.Descripcion` pasa de "…en la cuenta del socio" a "…en la cuenta del cliente". No toca códigos, nombres, banderas, otras filas, permisos por canal (incluido SIS) ni transacciones | `TipoTransaccion` heredado (sin la fila, no hace nada) | **Aplicada y verificada (2026-12-09)**: verificación previa = APLICAR; posterior 2/2 OK; 11 tipos y 8 permisos por canal conservados; 0 transacciones de desembolso; SIS de `Desembolso_Credito` sigue con `Permitido = 0`; verificador de cierre 26/26 y 7/7. Las tres huellas SHA-256 coinciden en los prefijos visibles; los valores completos aún no se han comparado | Restaura los bytes anteriores; se niega sobre un texto desconocido (57478) | Textos anterior y nuevo fijados por sus bytes (57478 y 57477, este también ante un script con otra codificación); 57479 si quedara la palabra. Ver `E7-01-cierre.md` §3 |

## 3. SeguridadDB (en este orden)

| # | Migración | Qué hace | Depende de | Estado Azure | Reversión |
| --- | --- | --- | --- | --- | --- |
| 0 | `202612030900_e111_limite_evento` | Solo `PAR_LIMITE_REGISTRADO` (`PAR_FERIADO_EDITADO` ya está en develop, #619) | `Auditoria.TipoEvento` | **Aplicada** (E1-11, #621; de develop, E7 no la modifica) | De E1-11 |
| 1 | `202612011100_e7401_evento_rechazo` | Evento `TRX_RECHAZADA` | `Auditoria.TipoEvento` | **Aplicada y verificada** | Borra el evento |
| 2 | `202612021005_e706_aprobacion_monetaria` | Operación E0-08 `CAJA-MONETARIA` | `Seguridad.TransaccionesInterfaz` | **Aplicada y verificada** | No borra si ya hay solicitudes |
| 3 | `202612021010_e7401_evento_operacion` | Evento `TRX_OPERACION` (procesos SIS) | `Auditoria.TipoEvento` | **Aplicada y verificada** | Borra el evento |

`202612021005` se renombró desde `202612021000` (sello que ocupa #618). Los eventos
`REGISTRAR_DEPOSITO` y `REGISTRAR_RETIRO` ya existen en Azure.

## 4. Verificación de Azure

El esquema, las restricciones, los índices, los eventos de auditoría y el autorizador de tres
capas ya fueron verificados. Para inspeccionar el estado, usar
`scripts/sql/verificacion/e7_esquema_ventanilla.sql` en ambas bases. La consulta es de solo
lectura y muestra la verificación de la reconciliación y la intercalación de `IdAgencia`.

## 5. Dependencia del código con las migraciones

El núcleo E7 usa `@ComisionAplicada` y el autorizador de tres capas. Ambos están disponibles
en Azure. Las banderas de depósito y retiro siguen apagadas. Las decisiones de configuración
institucional se gestionan por separado.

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

## 7. Reconciliación de `202612011000` (SonarCloud, PR #622)

SonarCloud aplica la regla de PL/SQL RSPEC-2453 al DDL de SQL Server. Para las instalaciones
nuevas, el archivo `202612011000_e7401_secuencia_comprobante.up.sql` declara ahora
`IdAgencia varchar(3) NOT NULL`. La reconciliación agrega la misma restricción en instalaciones
nuevas y en bases que ejecutaron el DDL original.

- **Estado en Azure**: `IdAgencia varchar(3) NOT NULL` con la intercalación original
  `SQL_Latin1_General_CP1_CI_AS`, `PK_SecuenciaComprobante (IdAgencia, IdCanal)` y
  `CK_SecuenciaComprobante_Agencia`. La reconciliación ya se aplicó manualmente.
- **Hash original de `202612011000_e7401_secuencia_comprobante.up.sql`** (commit `dd7499ef`,
  2026-12-01): blob git `6fa8b7ddcd2f694937263194507daa262da102a2`; SHA-256 del contenido con fin
  de línea LF `6573656948c22e4813b9fce7a589052a3cfecd3e173fd9ed387d25603cc80b4b`. En Windows,
  con `core.autocrlf`, el archivo en disco es CRLF y su SHA-256 difiere; el contenido es el mismo.
- **Migración nueva `202612031000_e7401_secuencia_comprobante_varchar`** (sello libre en el árbol,
  la historia y las 238 ramas remotas; error 57451, libre): convierte `IdAgencia` a `varchar(3)`
  si aún no lo es, conservando la intercalación de la columna, `PK_SecuenciaComprobante` y las
  filas; agrega `CK_SecuenciaComprobante_Agencia CHECK (DATALENGTH(IdAgencia) = 3)`, la garantía
  que daba `char(3)` y que la aplicación ya exige. Bloquea la tabla, rechaza agencias que no tengan
  tres caracteres y verifica tipo, intercalación, PK, restricción y número de filas antes de
  confirmar. Idempotente y atómica. La unión con
  `Organizacion.Agencia.IdAgencia` (`char(3)`) se verificó en SQL Server.
- **Pruebas** (`test_secuencia_comprobante_sql_local.py`, bases desechables): conversión del texto
  aplicado en Azure con datos, idempotencia, PK y filas conservadas, unión con `Organizacion.Agencia`,
  rechazo de duplicados, de dos o cuatro caracteres y de nulos, numeración sobre el esquema nuevo,
  intercalación de la columna distinta de la de la base, base nueva ya en `varchar`, datos inválidos
  y destino sin confirmar sin cambios, y reversión sin efectos. En el laboratorio E7 se aplicó con
  la fila real (`001`, canal 4) conservada.
- **Trazabilidad del ejecutor E0-01**: la aplicación manual en Azure no registró un hash en
  `Migracion.Bitacora`. Si otro ambiente registró el archivo original mediante el ejecutor,
  este detectará el cambio como una migración alterada. El commit y los hashes anteriores
  identifican el SQL que se ejecutó en esos ambientes.
