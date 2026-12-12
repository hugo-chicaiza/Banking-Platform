# E7 · Paquete de migraciones para SSMS

Estado al 12-12-2026, contra `origin/develop` `f02df858`.

En este documento se ordenan las migraciones, la configuración y los verificadores que faltan para habilitar E7 en enquohub1. Nada de esto se ejecutó en Azure. Las migraciones se aplican a mano en SSMS.

## Evidencia de Azure (12-12-2026)

**Estado: los grupos A, B y C están aplicados.** Ninguna migración de E7 queda pendiente.

| Ejecución | CooperativaDB | SeguridadDB |
| --- | --- | --- |
| Primera | 17 de 20 controles: grupo A completo; faltaban B2 y C1 | Faltaban `CAJ_APORTE` y `CAJ_PAGO_REDENCION` (B1) |
| Última, después de B1, B2 y C1 | 20 de 20 controles de migraciones e índices; `APR_MAX_INTENTOS_RECUPERACION` = 10; las siete banderas en `false`; las cuatro plantillas de ventanilla y aportes vigentes | 9 de 9 objetos; 23 de 23 eventos activos; tareas de aprobaciones con ejecuciones exitosas; resultados 5 a 8 vacíos; 5 rechazos históricos `SOLICITUD_DESACTUALIZADA` |

C1 se aplicó antes de desplegar el código de E0-08, lo que es compatible. Después del despliegue de E0-08 (#717), los verificadores se repitieron: `APR_MAX_INTENTOS_RECUPERACION` = 10, las siete banderas en `false`, las tres tareas de aprobaciones con ejecuciones exitosas hacia las 17:11:50 UTC, los resultados 5 a 8 vacíos y solo los cinco rechazos históricos.

Pendiente fuera de las migraciones: el grupo D (configuración VENT de aportes y redenciones) y el grupo E (habilitación). Su orden está en [E7-orden-habilitacion-ventanilla.md](E7-orden-habilitacion-ventanilla.md).
- La migración opcional de E1-04 `202611240900_e104_roles_aprobacion` (SeguridadDB) no está aplicada. No forma parte de E7 y este paquete no la incluye. Para aplicarla se necesita el permiso institucional `E104_PERMISO_APROBAR_ROLES`.

## Antes de empezar

1. Ejecutar los dos verificadores, que son de solo lectura, y guardar sus resultados:
   - `Backend/scripts/sql/verificacion/e7_habilitacion_cooperativa.sql` sobre CooperativaDB (10 resultados).
   - `Backend/scripts/sql/verificacion/e7_e008_verificacion_seguridad.sql` sobre SeguridadDB (9 resultados).
2. El resultado 1 de la verificación de CooperativaDB dice qué migraciones faltan. **Se aplican solo las migraciones que falten.** Todas son idempotentes; aun así, una que ya está aplicada no se vuelve a ejecutar.
3. Cada migración exige, en la misma sesión:

   ```sql
   EXEC sp_set_session_context N'migration_database', N'CooperativaDB'; -- o N'SeguridadDB'
   ```

   Si el contexto no coincide, la migración se detiene con `THROW` y no modifica nada.
4. Comprobar el SHA-256 de cada archivo antes de abrirlo. Los valores de la tabla se calcularon sobre el contenido con fin de línea LF, tal como queda en git. En Windows:

   ```powershell
   git show origin/develop:Backend/migrations/cooperativa/<archivo> | Out-File -Encoding ascii tmp.sql; Get-FileHash tmp.sql -Algorithm SHA256
   ```

   La forma más segura es `git show <rama>:<ruta> | sha256sum` en Git Bash.

## Orden

Dentro de cada grupo, primero SeguridadDB y después CooperativaDB. Así, cuando el código emite un evento de auditoría, el tipo de evento ya existe.

### Grupo A · Integradas en `develop`; **aplicadas en Azure** (no volver a ejecutar)

| # | Base | Migración | SHA-256 (`.up.sql`) |
| --- | --- | --- | --- |
| A1 | SeguridadDB | `202612031330_e708_aprobacion_reverso` | `31d3c5b56b91b496c4ecbb2af0f99cc9b913b57ed74635ffddde15fc85a8d11b` |
| A2 | SeguridadDB | `202612031640_e711_evento_transferencia` | `a2a7fcfb8488e88b3ea63e86b9f341161410f105bc19b54ebd8852e3005001a6` |
| A3 | SeguridadDB | `202612081200_e609_aportes` | `633fa16f4e0a249d6d9c21eac8bc058d9e719acced4772ed10574ac757597e00` |
| A4 | SeguridadDB | `202612081500_e707_eventos_comprobante` | `e77182426175e15f048452d2919e85f59f4aa2966bab5753f0a3f56b448f21f7` |
| A5 | SeguridadDB | `202612081510_e705_eventos_comision` | `2321b148d33b4f0acfeaf8ceb8b38901eae7ee7b2e8fd5a96878e24dbc4a3b0c` |
| A6 | SeguridadDB | `202612101001_caj_limite_efectivo_evento` | `8d70748ab90bc6bea388367d6de17e8b4c4a962e7f7d8a8f7fb517913e3a5b9a` |
| A7 | CooperativaDB | `202612011450_e705_trazabilidad_comision` | `7336ca04c02f8f118dbfad31c60dc419f6a2f502bf0034c9d516930faeac2d0b` |
| A8 | CooperativaDB | `202612011500_e705_autorizacion_comision` | `51b7da522e8b67fe9ac10f68c8bb08fb115e7f3aaf46782e9bcfc585943f9876` |
| A9 | CooperativaDB | `202612031220_e709_devolucion_parcial` | `2f8fdfd23bad7c013103c9babebc3682e0623ad3c0e617e9b02d2f522884ab75` |
| A10 | CooperativaDB | `202612031610_e708_reverso_ventanilla` | `fd499310221cf4d8ea354a2a7326bf9f4820cc2401ff1f75bccfd69655addae4` |
| A11 | CooperativaDB | `202612031630_e708_movimiento_caja_denominacion` | `a0324ab594ac0fac81022e354ecc54bd87555a945e1bc6bd8bbff2371674d7de` |
| A12 | CooperativaDB | `202612031640_e711_cupo_recepcion` | `b713388ab42c7a4e6e278d0fab8efc4a1f0ebb0668e4cfe424d49a23b60710d4` |
| A13 | CooperativaDB | `202612031650_e708_inventario_jornada` | `5580c8d44e75da5b594c584e0c51bd46770b41c5b7dd296fbf2ff8201b35b59d` |
| A14 | CooperativaDB | `202612081200_e609_aportes` | `6a95f202e5e8951f8ee44dc48f031dda085083d02c354b3f9cc2c67a71c7144e` |
| A15 | CooperativaDB | `202612081600_e708_diferencia_sin_autorizar` | `588d0d7c0cb9d8906ea94c360dc55b7cd0aed41de5afa38595e1da63c3a862e0` |
| A16 | CooperativaDB | `202612081700_e702_horario_caja` | `ae8171fc6bda733f3dc7a2a0416100db01f1242ceff58ae645eba7b1155f288c` |
| A17 | CooperativaDB | `202612081800_e705_impuesto_comision` | `ea7924658be8df12a500538a6408599c418e93419523be34d043eac3affc912b` |
| A18 | CooperativaDB | `202612101000_caj_monto_minimo_apertura` | `0866a5c3deb1fefbd8f03a1178b985e72dd8fb9a347b038363682bbb34593e29` |

Las migraciones anteriores a diciembre, como `e7401_*`, `e703_*` y `e706_*`, también figuran como aplicadas.

### Grupo B · E7-10, PR #715 integrado y desplegado; **aplicadas en Azure**


| # | Base | Archivo | SHA-256 |
| --- | --- | --- | --- |
| B1 | SeguridadDB | `202612111001_e710_evento_aporte.up.sql` | `a3859a0606339cabf73d9dc086c5fb6d53506f07814041a4f1d9b8d6e9d7a69c` |
| B2 | CooperativaDB | `202612111000_e710_aporte_ventanilla.up.sql` | `ca7a3cf1e4428a415244f7e9635cf938a72a53a0a3278cdcc7545d3e1d1dd4ec` |
| — | CooperativaDB | `202612111000_e710_aporte_ventanilla.down.sql` | `498819696bda4e6115b23da2cfa50c189a65792fddbc05d232f236250f619939` |
| — | SeguridadDB | `202612111001_e710_evento_aporte.down.sql` | `e391bdd2afe91ff37914353bcd054bece5b4b4fd55c5b646b1671c8416bbfde4` |

### Grupo C · E0-08, PR #717 integrado y desplegado; **aplicada en Azure**

| # | Base | Archivo | SHA-256 |
| --- | --- | --- | --- |
| C1 | CooperativaDB | `202612121000_e008_maximo_intentos_recuperacion.up.sql` | `1658c323ea05b0306a8b88760be5af14593633bf7fb4ce202b811aa236dce59d` |
| — | CooperativaDB | `202612121000_e008_maximo_intentos_recuperacion.down.sql` | `52fef3e979055613d566fb8e1f944f9100d115078fddaabd97bebe6cccc71cfb` |

C1 crea el parámetro `APR_MAX_INTENTOS_RECUPERACION` con el valor 10. Si C1 todavía no se aplicó, el código usa 10 igualmente. Por eso C1 puede aplicarse antes o después del despliegue.

El código de E0-08 sí tiene que estar desplegado antes de encender `FUNCION_TRANSACCION_REVERSO` o `FUNCION_CAJA_APORTE`. Sin ese código, un rechazo definitivo deja la solicitud reintentándose cada 60 segundos, sin límite.

Los hashes de los grupos B y C corresponden a los commits `cd564faf` y `590bacad`. Son el contenido LF de git; una copia de trabajo con CRLF da otro hash con el mismo contenido.

### Grupo D · Configuración de E7-10 (**pendiente**)

| Archivo | SHA-256 |
| --- | --- |
| `Backend/scripts/sql/e7/configurar_e710_aportes.sql` | `c9c3533df3008ce48789fd2b5684d1a3b451a2cc8a2f16764acf701a5c867610` |

Este script solo carga los códigos de procesamiento que ya existen en el repositorio. **No** crea plantillas contables. Las plantillas `APORTE_CERTIFICADO` y `APORTE_REDENCION_CAJA` ya están vigentes en Azure, y los parámetros de aportes y redenciones tienen el valor 5 %.

### Grupo E · Habilitación, decisión institucional

El paquete no incluye ningún script que encienda funciones. Cada cambio lo hace una persona autorizada, por la API de parámetros o por la pantalla de catálogo, y así queda en la auditoría:

1. Catálogo VENT: `Permitido=1` por tipo de transacción. Revisar el resultado 3 de la verificación de CooperativaDB.
2. Banderas `FUNCION_CAJA_*`, `FUNCION_TRANSACCION_REVERSO` y `FUNCION_CAJA_APORTE`: el orden está en la [matriz](E7-matriz-habilitacion.md#pasos-para-completar-la-habilitación).

### Grupo F · Verificación posterior

Repetir las dos verificaciones del paso 1 y además, después de B1 y B2:

| Archivo | Base | SHA-256 |
| --- | --- | --- |
| `Backend/scripts/sql/verificacion/e710_cooperativa.sql` | CooperativaDB | `548b57c598966fce4bb69714fe0a87f9ae0593ddfd83be8aa73d9a9563480890` |
| `Backend/scripts/sql/verificacion/e710_seguridad.sql` | SeguridadDB | `e1399ce9beb97db3852fcc35f2f27aa5febe62f598fb8783db8fb975fa6c8bc6` |
| `Backend/scripts/sql/verificacion/e7_habilitacion_cooperativa.sql` | CooperativaDB | `ee2bbc9d8f15c0bc962287068fb48828c699af8fee4755741615a4939f3fef86` |
| `Backend/scripts/sql/verificacion/e7_e008_verificacion_seguridad.sql` | SeguridadDB | `af9cf37c857c86ee40b2b643745e22b1d0dbfcb99cd50b1aa4de69fd91107c0f` |

Los verificadores de cada historia que ya están en `develop`, como `e708_*`, `e705_*`, `e707_*`, `e702_horario_caja` y `e7_esquema_ventanilla`, se pueden ejecutar para obtener más detalle.

## Comprobaciones posteriores esperadas

- **Verificación de CooperativaDB:** resultado 1 sin filas `Falta`; resultado 9 con `APR_MAX_INTENTOS_RECUPERACION = 10`.
- **Verificación de SeguridadDB:** resultado 1 con todos los objetos de E0-08; resultado 2 con las cinco operaciones de E7 `Correcta` (`SEG-USUARIO-ROLES` es opcional, de E1-04); resultado 3 con `CAJ_APORTE` y `CAJ_PAGO_REDENCION` activos después de B1.
- **Verificación de SeguridadDB, resultado 8:** lista las solicitudes que siguen detenidas en `Aprobada`. Cada una se revisa y, si corresponde, se cierra con `POST /aprobaciones/{id}/cerrar-fallida`. Para cerrarla se necesita una persona distinta del solicitante, con permiso de aprobar y con una justificación. **No se corrigen con un `UPDATE` directo.**

## Reversión

- Cada `.down.sql` comprueba primero que no haya datos que se perderían. Si los hay, se detiene con `THROW`; C1, por ejemplo, se detiene con 57822 si alguien cambió el valor del parámetro.
- Se revierte en orden inverso: C → B2 → B1.
- Antes de revertir B2, la bandera `FUNCION_CAJA_APORTE` tiene que estar apagada.
- Las pruebas de aplicar, revertir y volver a aplicar se hicieron solo en copias locales desechables, con `test_e008_rechazo_definitivo_sql_local.py` y `test_e710_sql_local.py`.
